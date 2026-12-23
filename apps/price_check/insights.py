"""Small, code-calculated insights built from the saved Appertivo menus.

These helpers deliberately read the same stored comparison data as the Appertivo
page. They do not start a crawl, ask an AI model a new question, or make a
recommendation about what an owner should charge.
"""

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from statistics import median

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
    """Return a compact neighborhood report from the existing Appertivo rows."""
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

    # Give the ranking a shared visual scale. The bar is not a recommendation;
    # it simply makes the observed distance from the local midpoint scannable.
    largest_gap = max((abs(entry["percent"]) for entry in entries), default=0) or 1
    for entry in entries:
        entry["bar_width"] = round(abs(entry["percent"]) / largest_gap * 100, 1)
        entry["bar_side"] = "above" if entry["percent"] > 0 else "below" if entry["percent"] < 0 else "line"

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
