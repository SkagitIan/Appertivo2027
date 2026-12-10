"""Ingredient view of the review signals (code only, no AI): which ingredients guests talk about, per venue and vs. the market.

A dish finding is linked to ingredients through its menu item (via menu_analysis.dish_ingredients) or, failing that,
by finding ingredient words in the dish wording. Counts are distinct reviews; each venue's rate comes first, then the
competitor median, as in the market report.
"""
from collections import defaultdict
from statistics import median

from django.conf import settings

from apps.menu_analysis.api import dish_ingredients, ingredient_finder
from apps.menu_analysis.services.matcher import normalize
from apps.review_analysis.models import VenueReviewSummary

MAX_ROWS = 40


def _pattern(supporting):
    if supporting >= settings.REVIEW_RECURRING_MIN_RESTAURANTS:
        return "recurring_market_pattern"
    return "early_signal" if supporting >= settings.REVIEW_EARLY_SIGNAL_MIN_RESTAURANTS else "single_restaurant"


def _venue_ingredients(summary, find):
    menu_map = dish_ingredients(summary.venue)
    reviews, mentions, linked = defaultdict(set), defaultdict(lambda: [0, 0]), {"menu": 0, "wording": 0, "none": 0}
    for finding in summary.payload.get("dish_findings", []):
        name = finding.get("dish") or ""
        names, source = menu_map.get(normalize(name)), "menu"
        if not names:
            names, source = find(name), "wording"
        if not names:
            linked["none"] += 1
            continue
        linked[source] += 1
        for ingredient in names:
            reviews[ingredient].update(str(r) for r in finding.get("review_ids", []))
            mentions[ingredient][0] += finding.get("positive_count") or 0
            mentions[ingredient][1] += finding.get("negative_count") or 0
    return reviews, mentions, linked


def build_ingredient_section(run):
    """Return the ingredient section for a run's saved venue summaries."""
    summaries = list(VenueReviewSummary.objects.filter(run=run).select_related("venue"))
    find = ingredient_finder()
    per_venue, linking = {}, {}
    for summary in summaries:
        per_venue[summary.venue_id] = _venue_ingredients(summary, find)
        linking[summary.venue.name] = per_venue[summary.venue_id][2]
    subject = next((s for s in summaries if s.venue_id == run.subject_id), None)
    rivals = [s for s in summaries if s.venue_id != run.subject_id]
    names = set()
    for reviews, _, _ in per_venue.values():
        names.update(reviews)
    rows = []
    for name in names:
        def rate(s):
            analyzed = s.reviews_analyzed or 0
            return len(per_venue[s.venue_id][0].get(name, ())) / analyzed if analyzed else 0.0
        counts = {s.venue.name: len(per_venue[s.venue_id][0].get(name, ())) for s in summaries}
        total = sum(counts.values())
        if total < settings.REVIEW_MARKET_MIN_REVIEWS:
            continue
        rates = [rate(s) for s in rivals]
        supporting = sum(1 for s in rivals if name in per_venue[s.venue_id][0])
        sub_rate = rate(subject) if subject else None
        sub_mentions = per_venue[subject.venue_id][1].get(name, [0, 0]) if subject else [0, 0]
        med = median(rates) if rates else None
        rows.append({
            "ingredient": name, "pattern": _pattern(supporting) if supporting else "single_restaurant" if subject and counts.get(subject.venue.name) else "none",
            "distinct_reviews": total, "competitors_with": supporting, "competitors_compared": len(rivals),
            "subject_rate": None if sub_rate is None else round(sub_rate, 4), "subject_distinct_reviews": counts.get(subject.venue.name, 0) if subject else None,
            "subject_positive_mentions": sub_mentions[0], "subject_negative_mentions": sub_mentions[1],
            "competitor_median_rate": None if med is None else round(med, 4),
            "competitor_min_rate": round(min(rates), 4) if rates else None, "competitor_max_rate": round(max(rates), 4) if rates else None,
            "subject_position": ("not_observed_at_subject" if not sub_rate else "unknown" if med is None else
                                 "above_competitor_median" if sub_rate > med else "below_competitor_median" if sub_rate < med else "in_line_with_competitor_median"),
            "review_ids_by_restaurant": {s.venue.name: sorted(per_venue[s.venue_id][0][name]) for s in summaries if name in per_venue[s.venue_id][0]},
        })
    rows.sort(key=lambda r: (-r["competitors_with"], -r["distinct_reviews"], r["ingredient"]))
    return {"dish_to_ingredient_linking": linking, "ingredients": rows[:MAX_ROWS]}
