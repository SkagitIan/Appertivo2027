"""Stage 2 of review analysis: aggregate one restaurant's extracted signals.

No AI is used here. Every count is a number of distinct reviews, and every
finding keeps the review IDs that support it so it can be traced to its source.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

from django.conf import settings
from django.utils import timezone

from apps.competitive_analysis.models import RestaurantReviewSummary, ReviewAcquisition, ReviewExtraction, ReviewSignal

SCHEMA_VERSION = "1.0"
MAX_EVIDENCE_PER_FINDING = 3


def _quotes(signals):
    seen, out = set(), []
    for signal in signals:
        key = signal.evidence.casefold()
        if key not in seen:
            seen.add(key)
            out.append(signal.evidence)
        if len(out) >= MAX_EVIDENCE_PER_FINDING:
            break
    return out


def _ids(signals):
    return sorted({str(signal.review_id) for signal in signals}, key=int)


def _rate(count, total):
    return round(count / total, 4) if total else None


def _dish_key(signal):
    if signal.normalized_target:
        return signal.normalized_target, True
    if signal.topic == ReviewSignal.Topic.DISH and signal.target.strip():
        return signal.target.strip().title(), False
    return None, False


def _group(signals, key_fn):
    groups = defaultdict(list)
    for signal in signals:
        key = key_fn(signal)
        if key is not None and key != (None, False):
            groups[key].append(signal)
    return groups


def dish_findings(signals, analyzed):
    findings = []
    for (dish, on_menu), rows in _group(signals, _dish_key).items():
        by_sentiment = lambda value: {s.review_id for s in rows if s.sentiment == value}
        reviews = {s.review_id for s in rows}
        findings.append({
            "dish": dish, "on_menu": on_menu, "mention_count": len(reviews), "mention_rate": _rate(len(reviews), analyzed),
            "positive_count": len(by_sentiment("positive")), "negative_count": len(by_sentiment("negative")),
            "request_count": len({s.review_id for s in rows if s.stance == ReviewSignal.Stance.REQUEST}),
            "review_ids": _ids(rows), "evidence": _quotes(rows),
        })
    return sorted(findings, key=lambda item: (-item["mention_count"], item["dish"]))


def _is_experience(signal):
    return signal.topic != ReviewSignal.Topic.DISH and signal.stance != ReviewSignal.Stance.REQUEST


def experience_findings(signals, analyzed):
    rows = [s for s in signals if _is_experience(s)]
    findings = []
    for (topic, stance), group in _group(rows, lambda s: (s.topic, s.stance)).items():
        findings.append({"topic": topic, "stance": stance, "mention_count": len({s.review_id for s in group}),
                         "mention_rate": _rate(len({s.review_id for s in group}), analyzed),
                         "review_ids": _ids(group), "evidence": _quotes(group)})
    return sorted(findings, key=lambda item: (-item["mention_count"], item["topic"], item["stance"]))


def occasion_findings(signals, analyzed):
    rows = [s for s in signals if s.occasion != ReviewSignal.Occasion.NOT_STATED]
    findings = []
    for occasion, group in _group(rows, lambda s: s.occasion).items():
        count = len({s.review_id for s in group})
        findings.append({"occasion": occasion, "mention_count": count, "mention_rate": _rate(count, analyzed), "review_ids": _ids(group)})
    return sorted(findings, key=lambda item: (-item["mention_count"], item["occasion"]))


def explicit_requests(signals, analyzed):
    rows = [s for s in signals if s.stance == ReviewSignal.Stance.REQUEST]

    def key(signal):
        return signal.normalized_target or signal.target.strip().casefold() or signal.evidence.casefold()

    findings = []
    for _, group in _group(rows, key).items():
        label = group[0].normalized_target or group[0].target.strip() or group[0].evidence
        count = len({s.review_id for s in group})
        findings.append({"request": label, "topic": group[0].topic, "mention_count": count, "mention_rate": _rate(count, analyzed),
                         "review_ids": _ids(group), "evidence": _quotes(group)})
    return sorted(findings, key=lambda item: (-item["mention_count"], item["request"].casefold()))


def _keys_for_signal(signal):
    keys = []
    dish, _ = _dish_key(signal)
    if dish:
        keys.append(("dish", dish))
    if _is_experience(signal):
        keys.append(("experience", f"{signal.topic}:{signal.stance}"))
    return keys


def emerging_changes(run, reviews, signals):
    """Compare mention rates between the earlier and later half of the run window."""
    start, end = run.review_start, run.review_end
    if not start or not end or end <= start:
        return []
    midpoint = datetime.combine(start + (end - start) / 2, time.min, tzinfo=timezone.get_current_timezone()) if (end - start).days else None
    if midpoint is None:
        return []
    dated = {review.pk: review for review in reviews if review.published_at}
    earlier = {pk for pk, review in dated.items() if review.published_at < midpoint}
    later = set(dated) - earlier
    minimum = settings.REVIEW_CHANGE_MIN_REVIEWS_PER_HALF
    if len(earlier) < minimum or len(later) < minimum:
        return []
    buckets = defaultdict(lambda: {"earlier": set(), "later": set()})
    for signal in signals:
        if signal.review_id not in dated:
            continue
        side = "earlier" if signal.review_id in earlier else "later"
        for key in _keys_for_signal(signal):
            buckets[key][side].add(signal.review_id)
    changes = []
    for (kind, name), sides in buckets.items():
        total = len(sides["earlier"]) + len(sides["later"])
        before, after = len(sides["earlier"]) / len(earlier), len(sides["later"]) / len(later)
        if total < settings.REVIEW_CHANGE_MIN_MENTIONS or abs(after - before) < settings.REVIEW_CHANGE_MIN_RATE_SHIFT:
            continue
        changes.append({"kind": kind, "name": name, "direction": "rising" if after > before else "falling",
                        "earlier_rate": round(before, 4), "later_rate": round(after, 4),
                        "earlier_reviews_analyzed": len(earlier), "later_reviews_analyzed": len(later),
                        "review_ids": sorted(map(str, sides["earlier"] | sides["later"]), key=int)})
    return sorted(changes, key=lambda item: (-abs(item["later_rate"] - item["earlier_rate"]), item["kind"], item["name"]))


def _coverage(restaurant, reviews, window_reviews, reviews_available):
    acquisition = ReviewAcquisition.objects.filter(restaurant=restaurant).order_by("-created_at").first()
    limit_reached = bool(acquisition and acquisition.collection_limit and acquisition.reviews_retrieved >= acquisition.collection_limit)
    analyzed = len(reviews)
    if reviews_available is None:
        sampled = True if limit_reached else None
    else:
        sampled = analyzed < reviews_available
    return {
        "reviews_available": reviews_available, "reviews_in_window": window_reviews, "reviews_analyzed": analyzed,
        "reviews_with_signals": len({r.pk for r in reviews if r.signals_in_run}),
        "sampled_or_capped": sampled, "collection_limit_reached": limit_reached,
        "note": "reviews_available is unknown unless the provider reported a total." if reviews_available is None else "",
    }


def build_restaurant_summary(run, restaurant, *, role, window_reviews=None, reviews_available=None):
    """Calculate and save the summary for one restaurant. Returns the saved row."""
    extractions = ReviewExtraction.objects.filter(run=run, review__restaurant=restaurant).select_related("review")
    reviews = [row.review for row in extractions]
    signals = list(ReviewSignal.objects.filter(run=run, review__restaurant=restaurant).order_by("review_id", "pk"))
    with_signals = {s.review_id for s in signals}
    for review in reviews:
        review.signals_in_run = review.pk in with_signals
    analyzed = len(reviews)
    payload = {
        "schema_version": SCHEMA_VERSION, "restaurant_id": str(restaurant.pk), "role": role,
        "period_start": run.review_start.isoformat() if run.review_start else None,
        "period_end": run.review_end.isoformat() if run.review_end else None,
        "review_coverage": _coverage(restaurant, reviews, window_reviews if window_reviews is not None else analyzed, reviews_available),
        "dish_findings": dish_findings(signals, analyzed), "experience_findings": experience_findings(signals, analyzed),
        "occasions": occasion_findings(signals, analyzed), "explicit_requests": explicit_requests(signals, analyzed),
        "emerging_changes": emerging_changes(run, reviews, signals),
    }
    summary, _ = RestaurantReviewSummary.objects.update_or_create(
        run=run, restaurant=restaurant,
        defaults={"role": role, "period_start": run.review_start, "period_end": run.review_end,
                  "reviews_analyzed": analyzed, "payload": payload},
    )
    return summary
