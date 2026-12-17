"""Small, code-calculated insights built from the saved PriceGap menus.

These helpers deliberately read the same stored comparison data as the PriceGap
page. They do not start a crawl, ask an AI model a new question, or make a
recommendation about what an owner should charge.
"""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from statistics import median

from apps.menu_analysis import api as menu_api
from apps.menu_analysis.services.matcher import normalize

from . import owner, services


def _money(value):
    try:
        return Decimal(str(value)) if value is not None else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _ordinal(value):
    if 10 < value % 100 < 14:
        return f"{value}th"
    return f"{value}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(value % 10, 'th') }"


def neighborhood_snapshot(restaurant):
    """Return a compact neighborhood report from the existing PriceGap rows."""
    from apps.price_check import owner as owner_report

    report = owner_report.report(restaurant)
    comparison = services.comparison(restaurant) if restaurant.venue_id else None
    competitors = (comparison or {}).get("competitors", [])
    by_name = {venue.name: venue for venue in competitors}

    ratios = defaultdict(list)
    dishes = defaultdict(set)
    subject_ratios = []
    for row in report.get("rows", []):
        typical = _money(row.get("median"))
        mine = _money(row.get("price"))
        if not typical or typical <= 0 or not mine or mine <= 0:
            continue
        subject_ratios.append(mine / typical)
        for peer in row.get("peers", []):
            price = _money(peer.get("price"))
            name = peer.get("venue")
            if price is None or price <= 0 or not name:
                continue
            ratios[name].append(price / typical)
            dishes[name].add(row.get("name") or "dish")

    subject_index = median(subject_ratios) if subject_ratios else None
    entries = [{"name": restaurant.name, "venue": restaurant.venue, "index": subject_index,
                "dishes": len(subject_ratios), "is_subject": True}]
    for name, values in ratios.items():
        venue = by_name.get(name)
        if venue is None or len(values) < 2:
            continue
        entries.append({"name": name, "venue": venue, "index": median(values), "dishes": len(dishes[name]), "is_subject": False})

    entries = [entry for entry in entries if entry["index"] is not None]
    entries.sort(key=lambda entry: (entry["index"], entry["name"].casefold()))
    subject_entry = next((entry for entry in entries if entry["is_subject"]), None)
    peer_entries = [entry for entry in entries if not entry["is_subject"]]
    if subject_entry is None or len(subject_ratios) < 2 or not peer_entries:
        return {"available": False, "reason": "We need at least two comparable dishes to place your menu in the neighborhood."}

    for position, entry in enumerate(entries, 1):
        entry["position"] = position
        entry["percent"] = round(float((entry["index"] - 1) * 100), 1)
        entry["percent_text"] = f"{abs(entry['percent']):g}% {'above' if entry['percent'] > 0 else 'below' if entry['percent'] < 0 else 'in line with'} the local midpoint"

    subject_rank = subject_entry["position"]
    competitor_count = max(0, len(entries) - 1)
    percent = subject_entry["percent"]
    if percent < 0:
        comparison_text = f"Your comparable dishes are {abs(percent):g}% below the local midpoint."
    elif percent > 0:
        comparison_text = f"Your comparable dishes are {percent:g}% above the local midpoint."
    else:
        comparison_text = "Your comparable dishes are in line with the local midpoint."

    # Map points use only coordinates already returned with the saved Places data.
    map_entries = [entry for entry in entries if entry["venue"] is not None and entry["venue"].latitude is not None and entry["venue"].longitude is not None]
    ranked_ids = {entry["venue"].pk for entry in map_entries}
    for venue in competitors:
        if venue.pk not in ranked_ids and venue.latitude is not None and venue.longitude is not None:
            map_entries.append({"name": venue.name, "venue": venue, "index": None, "dishes": 0, "is_subject": False})
            ranked_ids.add(venue.pk)
    if restaurant.venue.latitude is not None and restaurant.venue.longitude is not None and not any(e["is_subject"] for e in map_entries):
        map_entries.append(subject_entry)
    lats = [float(e["venue"].latitude) for e in map_entries]
    lngs = [float(e["venue"].longitude) for e in map_entries]
    lat_span = max(lats) - min(lats) if lats else 0
    lng_span = max(lngs) - min(lngs) if lngs else 0
    for entry in map_entries:
        lat = float(entry["venue"].latitude)
        lng = float(entry["venue"].longitude)
        entry["left"] = round(10 + (lng - min(lngs)) / (lng_span or 1) * 80, 1)
        entry["top"] = round(90 - (lat - min(lats)) / (lat_span or 1) * 80, 1)
        entry["distance"] = owner.miles_between(restaurant.venue, entry["venue"])

    closest = sorted((entry for entry in entries if not entry["is_subject"]),
                     key=lambda entry: (owner.miles_between(restaurant.venue, entry["venue"]) if entry["venue"] else 9999, entry["name"].casefold()))
    for entry in closest:
        entry["distance"] = owner.miles_between(restaurant.venue, entry["venue"])

    return {
        "available": True,
        "rank": subject_rank,
        "rank_text": f"You're the {_ordinal(subject_rank)} least expensive",
        "total": len(entries),
        "competitor_count": competitor_count,
        "comparison_text": comparison_text,
        "percent": percent,
        "dishes": len(subject_ratios),
        "entries": entries,
        "closest": closest[:5],
        "map_points": map_entries,
        "rows": report.get("rows", []),
        "as_of_date": report.get("as_of_date"),
    }


_GENERIC_DISHES = {
    "appetizer", "appetizers", "entree", "entrees", "side", "sides", "dessert", "desserts",
    "salad", "salads", "soup", "soups", "special", "specials", "lunch", "dinner", "brunch",
}
_DRINK_WORDS = {"bar", "beer", "beers", "cocktail", "cocktails", "coffee", "drink", "drinks", "wine", "wines"}


def _dish_key(item):
    text = normalize(item.get("name") or "")
    words = [word for word in text.split() if word not in {"the", "a", "an", "our", "house"}]
    return " ".join(words)


def _candidate_type(prevalence, local):
    if local:
        return "Local fit"
    if prevalence >= 0.5:
        return "Local favorite"
    return "Market gap"


def menu_opportunities(restaurant, *, limit=10):
    """Find repeated, priced menu items absent from the owner's saved menu.

    This is a deliberately modest first pass. Frequency is a menu signal, not
    a claim about sales or demand. The UI says that plainly beside the score.
    """
    subject = restaurant.venue
    if subject is None:
        return {"available": False, "reason": "Connect your Google restaurant listing first."}
    subject_items = menu_api.menu_items(subject) or []
    competitors = services.competitors_for(restaurant)
    competitor_items = {venue: menu_api.menu_items(venue) for venue in competitors}
    competitor_items = {venue: items for venue, items in competitor_items.items() if items}
    if not subject_items:
        return {"available": False, "reason": "Add your menu so we can find ideas that fit what you already serve."}
    if not competitor_items:
        return {"available": False, "reason": "We need saved nearby menus before we can find local menu opportunities."}

    subject_keys = {_dish_key(item) for item in subject_items if _dish_key(item)}
    subject_ingredients = {ingredient.casefold() for item in subject_items for ingredient in item.get("ingredients", [])}
    local_groups = menu_api.local_term_groups(subject)
    local_terms = [(term, group) for group in local_groups for term in group.get("terms", [])]
    groups = defaultdict(list)
    for venue, items in competitor_items.items():
        for item in items:
            if item.get("drink") or not item.get("name"):
                continue
            key = _dish_key(item)
            if not key or key in subject_keys or key in _GENERIC_DISHES:
                continue
            groups[key].append((venue, item))

    total = len(competitor_items)
    opportunities = []
    for key, rows in groups.items():
        one_per_venue = {}
        for venue, item in rows:
            one_per_venue.setdefault(venue.pk, (venue, item))
        rows = list(one_per_venue.values())
        venues = [venue for venue, _ in rows]
        count = len(venues)
        if count < 2:
            continue
        names = Counter(item["name"].strip() for _, item in rows)
        display_name = names.most_common(1)[0][0]
        prices = [_money(item.get("price")) for _, item in rows]
        prices = [price for price in prices if price is not None and price > 0]
        local_matches = [group for term, group in local_terms if term and term.casefold() in key]
        candidate_ingredients = {ingredient.casefold() for _, item in rows for ingredient in item.get("ingredients", [])}
        ingredient_fit = bool(subject_ingredients & candidate_ingredients)
        prevalence = count / total
        score = min(99, round(prevalence * 55 + (20 if local_matches else 0) + (15 if ingredient_fit else 0) + (10 if prices else 0)))
        category = next((item.get("section") for _, item in rows if item.get("section")), "Menu item")
        if any(word in f"{category} {key}" for word in _DRINK_WORDS):
            continue
        opportunities.append({
            "name": display_name,
            "key": key,
            "category": category,
            "score": score,
            "type": _candidate_type(prevalence, bool(local_matches)),
            "count": count,
            "total": total,
            "prevalence": round(prevalence * 100),
            "typical_price": median(prices) if prices else None,
            "low_price": min(prices) if prices else None,
            "high_price": max(prices) if prices else None,
            "venues": sorted((venue.name for venue in venues), key=str.casefold),
            "ingredient_fit": ingredient_fit,
            "local_fit": bool(local_matches),
            "why": ("It matches a local term from your area profile." if local_matches else
                    "Your menu shares ingredients with this kind of item." if ingredient_fit else
                    f"It appears on {count} of {total} nearby menus."),
        })

    opportunities.sort(key=lambda row: (-row["score"], -row["count"], row["name"].casefold()))
    return {
        "available": True,
        "opportunities": opportunities[:limit],
        "total_found": len(opportunities),
        "competitors": total,
        "subject_items": len(subject_items),
        "note": "These are repeated menu patterns from public menus. They are not proof of demand, sales or profit.",
    }
