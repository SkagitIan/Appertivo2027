"""Menu, price and local-market facts for the market report (code only; menu_analysis supplies the numbers).

Each fact is a small, bounded set of numbers calculated in code. The model may only describe them: every
menu finding cites one fact id, and code puts the fact's numbers back on the finding.
"""
from decimal import Decimal

from django.conf import settings

from apps.review_analysis.services.ingredients import GENERIC_INGREDIENTS

MIN_COMPETITORS = 3
MIN_DISH_COUNT = 3
GAP_MIN_COMPETITOR_SHARE = 0.5  # at least half of the compared competitors list it (and at least MIN_COMPETITORS)
STRENGTH_MIN_DIFFERENCE = 0.10
PROTEIN_PRICE_MIN_PERCENT = 10
LOCAL_GAP_MIN_COMPETITORS = 3
GAP_MIN_MEDIAN_SHARE = 0.03  # a gap on an ingredient that is under 3% of a typical competitor menu is noise
# Price comparisons only make sense for what a dish is built around, not for ingredient types that appear in half the menu.
PRICE_CATEGORIES = {"protein", "seafood", "produce", "grain"}
KINDS = ["ingredient_gap", "ingredient_strength", "price_overall", "price_category", "price_protein", "price_tier",
         "local_identity", "local_opening", "local_gap", "local_season", "style_gap"]
# Plain counts and comparisons may be stated as observations; anything that implies an opportunity stays a hypothesis.
OBSERVABLE = {"ingredient_strength", "price_overall", "price_category", "price_protein", "price_tier", "local_identity"}


def _ratio(subject, competitor):
    try:
        a, b = Decimal(subject), Decimal(competitor)
    except (TypeError, ArithmeticError):
        return None
    return round(float(a / b), 4) if b else None


def _percent(ratio):
    """+23.0 means 23% above the competitors; -19.0 means 19% below."""
    return round((ratio - 1) * 100, 1)


def build_menu_facts(menu_numbers, regional):
    """Return a prioritized, capped list of facts with ids m1, m2, ..."""
    facts = []

    def add(kind, label, numbers, *, partly_inferred=False):
        # Shares are shown as percentages so the text never says "0.2927".
        numbers = {**numbers, **{k.replace("share", "percent"): round(v * 100, 1) for k, v in numbers.items() if k.endswith("_share") and isinstance(v, (int, float))}}
        facts.append({"kind": kind, "label": label, "numbers": numbers, "partly_inferred": partly_inferred, "observable": kind in OBSERVABLE and not partly_inferred})

    if menu_numbers and menu_numbers.get("subject_has_menu") and menu_numbers.get("competitors_with_menu", 0) >= MIN_COMPETITORS:
        rows = [r for r in menu_numbers["ingredients"] if r["name"] not in GENERIC_INGREDIENTS]
        keep = ("subject_share", "subject_items", "competitor_median_share", "competitors_with", "competitors_compared")
        gaps = [r for r in rows if r["subject_items"] == 0 and r["competitors_with"] >= max(MIN_COMPETITORS, GAP_MIN_COMPETITOR_SHARE * r["competitors_compared"]) and (r["competitor_median_share"] or 0) >= GAP_MIN_MEDIAN_SHARE]
        for r in sorted(gaps, key=lambda r: (-r["competitors_with"], -(r["competitor_median_share"] or 0), r["name"]))[:3]:
            add("ingredient_gap", r["name"], {k: r[k] for k in keep})
        strong = [r for r in rows if r["subject_items"] >= MIN_DISH_COUNT and (r["subject_share"] or 0) - (r["competitor_median_share"] or 0) >= STRENGTH_MIN_DIFFERENCE]
        for r in sorted(strong, key=lambda r: -((r["subject_share"] or 0) - (r["competitor_median_share"] or 0)))[:2]:
            add("ingredient_strength", r["name"], {k: r[k] for k in keep})
        # Many menus (fine dining especially) show no prices. Price facts rest only on venues that do, and say how many.
        coverage = menu_numbers.get("price_coverage") or {}
        priced_venues = coverage.get("competitors_with_prices", 0)
        overall = menu_numbers["overall_price"]
        ratio = _ratio(overall["subject_median"], overall["competitor_median"])
        if ratio is not None and priced_venues >= MIN_COMPETITORS:
            add("price_overall", "overall food menu price", {"subject_median_price": overall["subject_median"], "competitor_median_price": overall["competitor_median"], "percent_vs_competitors": _percent(ratio),
                                                             "venues_with_price": priced_venues, "competitors_compared": coverage.get("competitors_total")})
        cats = []
        for r in [c for c in menu_numbers["categories"] if c["name"] in PRICE_CATEGORIES]:
            ratio = _ratio(r["subject_median_price"], r["competitor_median_price"])
            if ratio is not None and r["subject_items"] >= MIN_DISH_COUNT and r["venues_with_price"] >= MIN_COMPETITORS and r["price_position"] in {"above_competitor_median", "below_competitor_median"}:
                cats.append((abs(ratio - 1), r, ratio))
        for _, r, ratio in sorted(cats, key=lambda c: -c[0])[:2]:
            add("price_category", r["name"], {"subject_median_price": r["subject_median_price"], "competitor_median_price": r["competitor_median_price"], "percent_vs_competitors": _percent(ratio), "venues_with_price": r["venues_with_price"]})
        proteins = []
        for r in menu_numbers["proteins"]:
            ratio = _ratio(r.get("subject_median_price"), r.get("competitor_median_price"))
            if ratio is not None and r["subject_items"] >= MIN_DISH_COUNT and r["venues_with_price"] >= MIN_COMPETITORS and abs(_percent(ratio)) >= PROTEIN_PRICE_MIN_PERCENT:
                proteins.append((abs(_percent(ratio)), r, ratio))
        for _, r, ratio in sorted(proteins, key=lambda p: -p[0])[:3]:
            add("price_protein", r["name"], {"subject_median_price": r["subject_median_price"], "competitor_median_price": r["competitor_median_price"], "percent_vs_competitors": _percent(ratio), "venues_with_price": r["venues_with_price"]})
    tier = (menu_numbers or {}).get("price_tier") or {}
    if tier.get("available") and tier["competitors_with_tier"] >= MIN_COMPETITORS:
        add("price_tier", "Google price level", {k: tier[k] for k in ("subject_level", "competitor_median_level", "competitors_with_tier", "competitors_compared", "position")})
    if regional and regional.get("available") and regional["identity"].get("competitors_compared", 0) >= 1:
        ident = regional["identity"]
        add("local_identity", "local share of dishes", {k: ident[k] for k in ("subject_local_share", "competitor_median_local_share", "subject_local_share_sourced_only", "competitor_median_sourced_only", "competitors_compared", "subject_position")},
            partly_inferred=ident["partly_inferred"])
        terms = regional["local_terms"]
        for kind, gap in (("local_opening", "nobody_lists_it"), ("local_gap", "competitors_list_it_you_do_not")):
            # A finding about one named restaurant ("X is a regional recommendation") is not an opening for this menu.
            wanted = [r for r in terms if r["gap"] == gap and not r.get("venues_named")]
            if kind == "local_opening":  # an opening must be a local ingredient; cuisines and dishes of other kinds of restaurants are not
                wanted = [r for r in wanted if r["section"] == "local_ingredient"]
            else:
                wanted = [r for r in wanted if r["competitors_using"] >= LOCAL_GAP_MIN_COMPETITORS]
            for r in wanted[:2]:
                add(kind, r["title"], {"competitors_using": r["competitors_using"], "competitors_compared": r["competitors_compared"], "subject_items": r["subject_items"], "in_season_now": r["in_season_now"]},
                    partly_inferred=r["basis"] != "sourced")
        for r in [r for r in terms if r["seasonal_note"]][:2]:
            add("local_season", r["title"], {"seasonal_note": r["seasonal_note"], "months": r["months"], "competitors_using": r["competitors_using"]}, partly_inferred=r["basis"] != "sourced")
        for r in [t for t in regional["style_fit"]["tags"] if t["area_findings_pointing_at_it"] >= 1 and t["subject_position"] == "below_competitor_median"][:2]:
            add("style_gap", r["tag"], {"subject_share": r["subject_share"], "competitor_median_share": r["competitor_median_share"], "area_findings": r["area_findings_pointing_at_it"]}, partly_inferred="inferred" in r["area_basis"])
    facts = facts[:getattr(settings, "REVIEW_MENU_MAX_FACTS", 14)]
    for index, fact in enumerate(facts, start=1):
        fact["fact_id"] = f"m{index}"
    return facts


def validate_menu_findings(items, facts):
    """Return (findings, rejected). The fact's own label, numbers and flags always replace the model's."""
    by_id = {f["fact_id"]: f for f in facts}
    findings, rejected, seen = [], 0, set()
    for item in items if isinstance(items, list) else []:
        fact = by_id.get(item.get("fact_id")) if isinstance(item, dict) else None
        text = str(item.get("finding", "")).strip() if isinstance(item, dict) else ""
        if fact is None or not text or fact["fact_id"] in seen:
            rejected += 1
            continue
        seen.add(fact["fact_id"])
        wanted = item.get("interpretation")
        findings.append({"fact_id": fact["fact_id"], "kind": fact["kind"], "topic": str(item.get("topic", ""))[:80] or fact["label"],
                         "finding": text[:500], "label": fact["label"], "numbers": fact["numbers"], "partly_inferred": fact["partly_inferred"],
                         "interpretation": "observation" if wanted == "observation" and fact["observable"] else "hypothesis"})
    return findings, rejected
