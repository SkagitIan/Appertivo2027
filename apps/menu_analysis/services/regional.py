"""Step 5: the regional layer. Matches the area's sourced profile against venue menus in code (no AI, no cost).

Local terms come from the regional profile (local ingredients, local favorites, local interests). Terms from
findings the model could not source are kept but every result built on them is labeled partly inferred.
"""
from datetime import date
from statistics import median

from apps.market_data.models import Region, RegionalFinding, RegionalProfile
from apps.menu_analysis.services.matcher import tokens
from apps.menu_analysis.services.resolve import latest_venue_menu

LOCAL_SECTIONS = ("local_ingredient", "local_favorite", "local_interest")
STYLE_SECTIONS = ("culinary_style", "dining_vibe")

# Words in an area description that point at each dining-trend tag (tags come from market_data menu_tags).
TAG_KEYWORDS = {
    "wood_fired": ("wood-fired", "wood fired", "smoked", "barbecue", "bbq"), "shellfish": ("oyster", "clam", "mussel", "crab", "shellfish", "scallop"),
    "comfort_food": ("comfort",), "farm_seasonal": ("farm", "seasonal", "organic", "locally sourced"),
    "global_flavors": ("asian", "mexican", "thai", "mediterranean", "global", "fusion", "korean", "indian", "latin"),
    "plant_based": ("vegan", "vegetarian", "plant-based"), "gluten_free": ("gluten",), "brunch": ("brunch", "breakfast"),
    "shareable": ("shareable", "sharing", "family-style", "small plates"), "happy_hour": ("happy hour",), "kids": ("kid", "family"),
    "spicy": ("spicy",), "scratch_made": ("house-made", "scratch", "homemade"),
}


def region_for(venue):
    return Region.objects.filter(city=venue.city, region=venue.region or "", country_code=venue.country_code or "").first()


def local_terms(venue):
    """Local terms for the venue's town: [{title, section, basis, terms, months}], or [] with no regional profile."""
    region = region_for(venue)
    profile = RegionalProfile.objects.filter(region=region).first() if region else None
    if profile is None:
        return []
    out = []
    for finding in profile.findings.filter(section__in=LOCAL_SECTIONS):
        terms = [t for t in dict.fromkeys(str(x).lower().strip() for x in (finding.dishes or [])) if len(t) >= 3]
        if terms:
            out.append({"title": finding.title, "section": finding.section, "basis": finding.basis, "terms": terms, "months": list(finding.months or []),
                    "venues_named": list(finding.venues_named or [])})
    return out


def _has_phrase(words, phrase):
    n = len(phrase)
    return n > 0 and any(words[i:i + n] == phrase for i in range(len(words) - n + 1))


def _item_words(item):
    text = " ".join([item.name, item.description, " ".join(str(x) for x in (item.ingredients_explicit or []))])
    return tokens(text)


def _venue_menu(venue):
    menu = latest_venue_menu(venue)
    if menu is None:
        return None
    items = list(menu.items.all())
    for item in items:
        item.menu_tagged = menu.tags_version > 0  # tags_version 0 means dish tagging has not run: unknown, not "no tags"
    return items


def _matches(items, group):
    phrases = [tokens(t) for t in group["terms"]]
    return sum(1 for item in items if any(_has_phrase(_item_words(item), p) for p in phrases))


def _venue_local(items, groups):
    per_group = [_matches(items, g) for g in groups]
    any_match = sum(1 for item in items if any(_has_phrase(_item_words(item), tokens(t)) for g in groups for t in g["terms"]))
    sourced = [g for g in groups if g["basis"] == "sourced"]
    sourced_any = sum(1 for item in items if any(_has_phrase(_item_words(item), tokens(t)) for g in sourced for t in g["terms"]))
    total = len(items)
    return {"items": total, "local_items": any_match, "local_share": round(any_match / total, 4) if total else None,
            "local_share_sourced_only": round(sourced_any / total, 4) if total else None, "items_by_group": per_group}


def _tag_shares(items):
    if not items or not items[0].menu_tagged:
        return None
    counts = {}
    for item in items:
        for tag in item.tags:
            counts[tag] = counts.get(tag, 0) + 1
    return {tag: round(n / len(items), 4) for tag, n in counts.items()}


def _position(value, med):
    if value is None or med is None:
        return "unknown"
    return "above_competitor_median" if value > med else "below_competitor_median" if value < med else "in_line_with_competitor_median"


def regional_numbers(subject, competitors, *, today=None):
    groups = local_terms(subject)
    if not groups:
        return {"available": False, "reason": "No regional profile for the subject's town yet."}
    month = (today or date.today()).month
    subject_items = _venue_menu(subject)
    rival_items = {v.name: items for v in competitors if (items := _venue_menu(v)) is not None}
    partly_inferred = any(g["basis"] != "sourced" for g in groups)
    subject_local = _venue_local(subject_items, groups) if subject_items is not None else None
    rival_local = {name: _venue_local(items, groups) for name, items in rival_items.items()}
    shares = [r["local_share"] for r in rival_local.values() if r["local_share"] is not None]
    sourced_shares = [r["local_share_sourced_only"] for r in rival_local.values() if r["local_share_sourced_only"] is not None]
    identity = {
        "subject_local_share": subject_local and subject_local["local_share"],
        "subject_local_share_sourced_only": subject_local and subject_local["local_share_sourced_only"],
        "competitor_median_local_share": round(median(shares), 4) if shares else None,
        "competitor_median_sourced_only": round(median(sourced_shares), 4) if sourced_shares else None,
        "competitors_compared": len(shares),
        "subject_position": _position(subject_local and subject_local["local_share_sourced_only"], median(sourced_shares) if sourced_shares else None),
        "partly_inferred": partly_inferred,
    }
    rows = []
    for index, group in enumerate(groups):
        subject_count = subject_local["items_by_group"][index] if subject_local else None
        competitors_using = sum(1 for r in rival_local.values() if r["items_by_group"][index] > 0)
        in_season = (month in group["months"]) if group["months"] else None
        if subject_count is None:
            gap = "subject_has_no_menu"
        elif subject_count == 0 and competitors_using == 0:
            gap = "nobody_lists_it"  # an opening
        elif subject_count == 0:
            gap = "competitors_list_it_you_do_not"
        elif competitors_using == 0:
            gap = "only_you_list_it"
        else:
            gap = "listed_by_you_and_others"
        rows.append({"title": group["title"], "section": group["section"], "basis": group["basis"], "terms": group["terms"], "venues_named": group["venues_named"],
                     "subject_items": subject_count, "competitors_using": competitors_using, "competitors_compared": len(rival_local),
                     "gap": gap, "months": group["months"], "in_season_now": in_season,
                     "seasonal_note": ("in_season_nobody_lists_it" if in_season and gap == "nobody_lists_it" else
                                       "listed_by_you_out_of_season" if in_season is False and subject_count else None)})
    return {"available": True, "month": month, "identity": identity, "local_terms": rows, "style_fit": _style_fit(subject, subject_items, rival_items),
            "venues": {"with_menu": ([subject.name] if subject_items is not None else []) + list(rival_items)}}


def _style_fit(subject, subject_items, rival_items):
    """Menu tag shares vs. how often the area's style and vibe findings point at that tag."""
    region = region_for(subject)
    profile = RegionalProfile.objects.filter(region=region).first() if region else None
    findings = list(profile.findings.filter(section__in=STYLE_SECTIONS)) if profile else []
    subject_tags = _tag_shares(subject_items) if subject_items is not None else None
    rival_tags = [t for t in (_tag_shares(items) for items in rival_items.values()) if t is not None]
    rows = []
    for tag, words in TAG_KEYWORDS.items():
        pointing = [f for f in findings if any(w in f"{f.title} {f.detail}".lower() for w in words)]
        if not pointing and not (subject_tags and tag in subject_tags):
            continue
        rates = [t.get(tag, 0.0) for t in rival_tags]
        sub = None if subject_tags is None else subject_tags.get(tag, 0.0)
        rows.append({"tag": tag, "area_findings_pointing_at_it": len(pointing),
                     "area_basis": sorted({f.basis for f in pointing}), "subject_share": sub,
                     "competitor_median_share": round(median(rates), 4) if rates else None,
                     "subject_position": _position(sub, median(rates) if rates else None)})
    return {"subject_tagged": subject_tags is not None, "competitors_tagged": len(rival_tags), "tags": rows}
