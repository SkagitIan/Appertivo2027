"""Ingredient view of the review signals (code only, no AI): which ingredients guests talk about, per venue and vs. the market.

A dish finding is linked to ingredients through its menu item (via menu_analysis.dish_ingredients) or, failing that,
by finding ingredient words in the dish wording. Counts are distinct reviews; each venue's rate comes first, then the
competitor median, as in the market report.
"""
from collections import defaultdict
from statistics import median

from django.conf import settings

from apps.menu_analysis.api import dish_ingredients, ingredient_finder, local_term_groups, menu_ingredient_names, text_matches_terms
from apps.menu_analysis.services.matcher import normalize
from apps.review_analysis.models import VenueReviewSummary

MAX_ROWS = 40
# Words too broad to act on ("sauce", "meat", "fish"): kept out of the ranked list, still counted in the totals.
GENERIC_INGREDIENTS = {"sauce", "meat", "fish", "seafood", "dressing", "oil", "vegetable", "spice", "herb", "topping"}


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
    for row in rows:
        row["rate_difference"] = None if row["subject_rate"] is None or row["competitor_median_rate"] is None else round(row["subject_rate"] - row["competitor_median_rate"], 4)
        row["generic"] = row["ingredient"] in GENERIC_INGREDIENTS
    # Most different from the market first (by size of the gap, then evidence); generic words last.
    rows.sort(key=lambda r: (r["generic"], -abs(r["rate_difference"] or 0), -r["distinct_reviews"], r["ingredient"]))
    rows = rows[:MAX_ROWS]
    return {"dish_to_ingredient_linking": linking, "ingredients": rows,
            "requested_ingredients": _requested_ingredients(subject, rivals, find),
            "local_interests": _local_interests(subject, rivals)}


def _median_rate(values):
    return round(median(values), 4) if values else None


def _requested_ingredients(subject, rivals, find):
    """Ingredients guests ask for, and whether the subject and its competitors list them on their menus."""
    summaries = [s for s in [subject, *rivals] if s]
    asked = defaultdict(lambda: defaultdict(set))  # ingredient -> venue name -> review ids
    for summary in summaries:
        for request in summary.payload.get("explicit_requests", []):
            for ingredient in find(request.get("request") or ""):
                asked[ingredient][summary.venue.name].update(str(r) for r in request.get("review_ids", []))
    menus = {s.venue.name: menu_ingredient_names(s.venue) for s in summaries}
    rivals_with_menu = [s.venue.name for s in rivals if menus[s.venue.name] is not None]
    rows = []
    for ingredient, by_venue in asked.items():
        listing = [name for name in rivals_with_menu if ingredient in menus[name]]
        subject_menu = menus.get(subject.venue.name) if subject else None
        rows.append({
            "ingredient": ingredient, "requesting_restaurants": sorted(by_venue), "distinct_reviews": sum(len(v) for v in by_venue.values()),
            "subject_lists_it": None if subject_menu is None else ingredient in subject_menu,
            "competitors_listing_it": len(listing), "competitors_with_menu": len(rivals_with_menu),
            "not_listed_by_any_competitor": bool(rivals_with_menu) and not listing,
            "review_ids_by_restaurant": {name: sorted(ids) for name, ids in by_venue.items()}})
    return sorted(rows, key=lambda r: (-r["distinct_reviews"], r["ingredient"]))[:MAX_ROWS]


def _local_interests(subject, rivals):
    """How many guests' dish or request mentions touch each local term group (sourced or inferred, labeled)."""
    if subject is None:
        return []
    out = []
    for group in local_term_groups(subject.venue):
        def ids_for(summary):
            found = set()
            for finding in summary.payload.get("dish_findings", []):
                if text_matches_terms(finding.get("dish") or "", group["terms"]):
                    found.update(str(r) for r in finding.get("review_ids", []))
            for request in summary.payload.get("explicit_requests", []):
                if text_matches_terms(request.get("request") or "", group["terms"]):
                    found.update(str(r) for r in request.get("review_ids", []))
            return found
        subject_ids = ids_for(subject)
        rival_ids = {s.venue.name: ids_for(s) for s in rivals}
        rates = [len(rival_ids[s.venue.name]) / s.reviews_analyzed if s.reviews_analyzed else 0.0 for s in rivals]
        if not subject_ids and not any(rival_ids.values()):
            continue
        sub_rate = len(subject_ids) / subject.reviews_analyzed if subject.reviews_analyzed else 0.0
        out.append({"title": group["title"], "basis": group["basis"], "terms": group["terms"],
                    "subject_distinct_reviews": len(subject_ids), "subject_rate": round(sub_rate, 4),
                    "competitors_with": sum(1 for v in rival_ids.values() if v), "competitors_compared": len(rivals),
                    "competitor_median_rate": _median_rate(rates),
                    "review_ids_by_restaurant": {name: sorted(ids) for name, ids in {subject.venue.name: subject_ids, **rival_ids}.items() if ids}})
    return sorted(out, key=lambda r: (-r["subject_distinct_reviews"], r["title"]))
