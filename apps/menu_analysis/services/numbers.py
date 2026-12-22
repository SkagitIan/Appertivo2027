"""Step 3: per-venue and market numbers from stored dish-ingredient links. Code only: no AI, no cost.

Rules (same as review analysis): each venue's own rate first, then the competitor median and range with one vote
per venue. `inferred` links are model guesses and never count as something a menu says. A missing price stays
unknown, never zero. A dish's price is its starting price (`price_min`, else `price_max`).
"""
from collections import defaultdict
from decimal import Decimal
from statistics import median

from django.conf import settings

from apps.menu_analysis.models import DishIngredient, DishResolution, Ingredient
from apps.menu_analysis.services.resolve import latest_venue_menu
from apps.market_data.services.prices import comparison_price

MIN_PRICED_EACH_SIDE = 3  # a premium needs at least this many priced dishes with and without the ingredient
MIN_VENUES_FOR_MARKET_PREMIUM = 2
MIN_ITEMS_TO_REPORT = 3  # ingredients/allergens seen on fewer dishes across all venues are left out as noise
IN_LINE_BAND = Decimal("0.05")  # within 5% of the competitor median counts as in line
PROTEIN_CATEGORIES = {"protein", "seafood"}
# Drinks are left out of every dish number: a cocktail list would otherwise dilute shares and drag price medians down.
BEVERAGE_WORDS = ("cocktail", "wine", "beer", "drink", "beverage", "spirit", "liquor", "whiskey", "whisky", "bourbon", "scotch", "vodka", "gin ",
                  "tequila", "rum ", "brandy", "cordial", "sake", "cider", "bubbl", "coffee", "tea ", "soda", "mocktail", "on tap", "by the glass", "bottle")
# Price medians use main-course items only: starters, sides, desserts and kids' items are priced on a different scale, so mixing
# them in makes a menu look cheap or dear by its composition. Shares and counts still include them.
NON_MAIN_WORDS = ("appetizer", "starter", "small plate", "side", "dessert", "sweet", "kid", "child", "snack", "extra", "add-on", "add on", "soup", "sauce", "topping")
NON_FOOD_CATEGORIES = {"drink"}
FOOD_CATEGORIES = {"protein", "seafood", "dairy", "produce", "grain", "legume", "nut_seed"}


def is_beverage(item, ingredient_categories):
    """A drink by its menu section ("Cocktails", "Wine by the glass") or because its only ingredients are drinks and mixers."""
    section = f" {(item.category or '').lower()} "
    if any(word in section for word in BEVERAGE_WORDS):
        return True
    return bool(ingredient_categories & NON_FOOD_CATEGORIES) and not (ingredient_categories & FOOD_CATEGORIES)


def is_main_course(item):
    """False for items in a section named like a starter, side, dessert or kids' menu. Unnamed sections count as main."""
    section = (item.category or "").lower()
    return not any(word in section for word in NON_MAIN_WORDS)


def _money(value):
    return None if value is None else f"{value.quantize(Decimal('0.01'))}"


def _price(item):
    return comparison_price(item)


def _group(items_by_key, prices):
    """{key: {items, priced_items, median_price}} where items_by_key maps key -> set of item ids."""
    out = {}
    for key, ids in items_by_key.items():
        priced = [prices[i] for i in ids if prices.get(i) is not None]
        out[key] = {"items": len(ids), "priced_items": len(priced), "median_price": median(priced) if priced else None}
    return out


def venue_numbers(venue):
    """Numbers for the venue's newest usable menu, or None when it has no menu."""
    menu = latest_venue_menu(venue)
    if menu is None:
        return None
    all_items = list(menu.items.all())
    ingredients = {i.pk: i for i in Ingredient.objects.all()}
    links = defaultdict(set)  # item id -> ingredient ids, with ancestors rolled up
    for link in DishIngredient.objects.filter(venue_item__menu=menu).exclude(provenance="inferred"):
        ing = ingredients[link.ingredient_id]
        while ing is not None:
            links[link.venue_item_id].add(ing.pk)
            ing = ingredients.get(ing.parent_id)
    beverages = {i.pk for i in all_items if is_beverage(i, {ingredients[x].category for x in links.get(i.pk, ())})}
    items = [i for i in all_items if i.pk not in beverages]
    links = defaultdict(set, {k: v for k, v in links.items() if k not in beverages})
    any_priced = [_price(i) for i in items if _price(i) is not None]
    prices = {item.pk: (_price(item) if is_main_course(item) else None) for item in items}
    total = len(items)
    by_ingredient, by_category, by_allergen, by_protein = defaultdict(set), defaultdict(set), defaultdict(set), defaultdict(set)
    for item_id, ids in links.items():
        for ing_id in ids:
            ing = ingredients[ing_id]
            by_ingredient[ing.name].add(item_id)
            by_category[ing.category].add(item_id)
            for allergen in ing.allergens or []:
                by_allergen[allergen].add(item_id)
            if ing.category in PROTEIN_CATEGORIES and ing.parent_id is None:
                by_protein[ing.name].add(item_id)
    groups = {"ingredients": _group(by_ingredient, prices), "categories": _group(by_category, prices),
              "allergens": _group(by_allergen, prices), "proteins": _group(by_protein, prices)}
    for group in groups.values():
        for entry in group.values():
            entry["share"] = round(entry["items"] / total, 4) if total else None
    # Premium: median price of priced dishes with the ingredient vs. without it.
    for name, entry in groups["ingredients"].items():
        with_ids = by_ingredient[name]
        with_prices = [prices[i] for i in with_ids if prices[i] is not None]
        without = [p for i, p in prices.items() if i not in with_ids and p is not None]
        if len(with_prices) >= MIN_PRICED_EACH_SIDE and len(without) >= MIN_PRICED_EACH_SIDE and median(without):
            entry["premium_vs_without"] = round(float(median(with_prices) / median(without) - 1), 4)
        else:
            entry["premium_vs_without"] = None
    priced = [p for p in prices.values() if p is not None]
    return {"venue_id": venue.pk, "venue": venue.name, "menu_id": menu.pk, "items": total, "beverage_items": len(beverages),
            "items_with_ingredients": len(links), "priced_items": len(any_priced), "main_priced_items": len(priced), "median_price": median(priced) if priced else None,
            "unresolved_items": DishResolution.objects.filter(venue_item__menu=menu, status="unresolved").exclude(venue_item_id__in=beverages).count(), **groups}


def _pattern(supporting):
    recurring = getattr(settings, "REVIEW_RECURRING_MIN_RESTAURANTS", 3)
    early = getattr(settings, "REVIEW_EARLY_SIGNAL_MIN_RESTAURANTS", 2)
    if supporting >= recurring:
        return "recurring_market_pattern"
    return "early_signal" if supporting >= early else ("single_restaurant" if supporting == 1 else "none")


def _position(subject_value, median_value, band=Decimal("0")):
    if subject_value is None:
        return "not_observed_at_subject"
    if median_value is None:
        return "no_competitor_value"
    low, high = median_value * (1 - band), median_value * (1 + band)
    return "above_competitor_median" if subject_value > high else "below_competitor_median" if subject_value < low else "in_line_with_competitor_median"


def _compare(kind, subject, competitors):
    """Compare one group (ingredients/categories/allergens/proteins) of the subject with competitor menus."""
    names = set(subject[kind]) if subject else set()
    for comp in competitors:
        names |= set(comp[kind])
    rows = []
    for name in sorted(names):
        total_items = sum(v[kind][name]["items"] for v in [*([subject] if subject else []), *competitors] if name in v[kind])
        if total_items < MIN_ITEMS_TO_REPORT:
            continue
        rates = [comp[kind].get(name, {}).get("share") or 0.0 for comp in competitors]
        supporting = sum(1 for comp in competitors if name in comp[kind])
        sub = subject[kind].get(name) if subject else None
        sub_rate = (sub["share"] if sub else 0.0) if subject else None
        row = {"name": name, "pattern": _pattern(supporting), "competitors_with": supporting, "competitors_compared": len(competitors),
               "subject_share": sub_rate, "subject_items": sub["items"] if sub else 0,
               "competitor_median_share": round(median(rates), 4) if rates else None,
               "competitor_min_share": min(rates) if rates else None, "competitor_max_share": max(rates) if rates else None,
               "subject_position": _position(Decimal(str(sub_rate)) if sub_rate is not None else None, Decimal(str(median(rates))) if rates else None)}
        sub_price = sub["median_price"] if sub else None
        comp_prices = [comp[kind][name]["median_price"] for comp in competitors if name in comp[kind] and comp[kind][name]["median_price"] is not None]
        row["subject_median_price"] = _money(sub_price)
        row["competitor_median_price"] = _money(median(comp_prices)) if comp_prices else None
        row["price_position"] = _position(sub_price, median(comp_prices) if comp_prices else None, IN_LINE_BAND) if sub_price is not None and comp_prices else "unknown"
        row["venues_with_price"] = len(comp_prices)
        if kind == "ingredients":
            lifts = [comp[kind][name]["premium_vs_without"] for comp in [*([subject] if subject else []), *competitors]
                     if name in comp[kind] and comp[kind][name]["premium_vs_without"] is not None]
            row["premium_vs_without_median"] = round(median(lifts), 4) if len(lifts) >= MIN_VENUES_FOR_MARKET_PREMIUM else None
            row["venues_with_premium"] = len(lifts)
        rows.append(row)
    return rows


PRICE_LEVELS = {"PRICE_LEVEL_FREE": 0, "PRICE_LEVEL_INEXPENSIVE": 1, "PRICE_LEVEL_MODERATE": 2, "PRICE_LEVEL_EXPENSIVE": 3, "PRICE_LEVEL_VERY_EXPENSIVE": 4}


def google_price_tier(venue):
    """Google's own price signal (level 1-4 and/or a dollar range), or None. Works when the menu shows no prices."""
    places = venue.places_normalized or {}
    level = PRICE_LEVELS.get(str(places.get("price_level") or ""))
    pr = places.get("price_range") or {}
    lo, hi = ((pr.get(k) or {}).get("units") for k in ("startPrice", "endPrice"))
    lo, hi = (int(lo) if str(lo or "").isdigit() else None), (int(hi) if str(hi or "").isdigit() else None)
    if not level and lo is None and hi is None:
        return None
    return {"level": level or None, "range_low": lo, "range_high": hi}


def price_coverage(subject_nums, comp_nums, missing):
    """How much of the menu pricing is actually public. Unpriced menus are normal (fine dining often omits prices), never a gap."""
    return {
        "subject_priced_items": subject_nums["priced_items"] if subject_nums else 0,
        "subject_items": subject_nums["items"] if subject_nums else 0,
        "competitors_total": len(comp_nums) + len(missing),
        "competitors_with_prices": len([n for n in comp_nums if n["priced_items"]]),
        "competitors_without_prices": sorted(n["venue"] for n in comp_nums if not n["priced_items"]) + sorted(missing),
    }


def price_tier_comparison(subject, competitors):
    """Subject's Google price level vs. the competitors' median level; None unless both sides have one."""
    mine = google_price_tier(subject)
    levels = [t["level"] for t in (google_price_tier(v) for v in competitors) if t and t["level"]]
    if not mine or not mine["level"] or not levels:
        return {"available": False, "competitors_with_tier": len(levels), "competitors_compared": len(competitors)}
    mid = median(levels)
    return {"available": True, "subject_level": mine["level"], "subject_range_low": mine["range_low"], "subject_range_high": mine["range_high"],
            "competitor_median_level": float(mid), "competitors_with_tier": len(levels), "competitors_compared": len(competitors),
            "position": "above_competitor_median" if mine["level"] > mid else "below_competitor_median" if mine["level"] < mid else "in_line_with_competitors"}


def market_numbers(subject, competitors):
    """Subject vs. competitors. Venues with no usable menu are listed and left out of every median."""
    subject_nums = venue_numbers(subject)
    comp_nums, missing = [], []
    for venue in competitors:
        nums = venue_numbers(venue)
        (comp_nums.append(nums) if nums else missing.append(venue.name))
    comp_prices = [n["median_price"] for n in comp_nums if n["median_price"] is not None]
    return {
        "subject": subject.name, "subject_has_menu": subject_nums is not None, "competitors_with_menu": len(comp_nums),
        "competitors_without_menu": missing,
        "price_coverage": price_coverage(subject_nums, comp_nums, missing),
        "price_tier": price_tier_comparison(subject, competitors),
        "overall_price": {"subject_median": _money(subject_nums["median_price"]) if subject_nums and subject_nums["median_price"] is not None else None,
                          "competitor_median": _money(median(comp_prices)) if comp_prices else None},
        **{kind: _compare(kind, subject_nums, comp_nums) for kind in ("ingredients", "categories", "proteins", "allergens")},
        "venues": {n["venue"]: {k: n[k] for k in ("items", "beverage_items", "items_with_ingredients", "priced_items", "unresolved_items")} for n in [*([subject_nums] if subject_nums else []), *comp_nums]},
    }
