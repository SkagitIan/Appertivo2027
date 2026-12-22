"""Presentation rules for the owner-facing PriceGap report.

This module deliberately sits above menu extraction, matching, and pricing. It
turns the stored comparison result into language an owner can trust without
changing which dishes or venues the comparison pipeline found.
"""
from decimal import Decimal
from statistics import median

from apps.market_data.services.competitors import distance_meters
from apps.menu_analysis.services.dish_compare import IN_LINE, _position

METERS_PER_MILE = 1609.344
LOCAL_MILES_DEFAULT = 5
RELIABLE_COMPARISONS = 3

STATUS_RANK = {
    "strong": 0,
    "within_range": 1,
    "directional": 2,
    "no_usable": 3,
}
STATUS_LABEL = {
    "strong": "Strong signal",
    "within_range": "Within range",
    "directional": "Directional",
    "no_usable": "No usable comparison",
}


def _money(value):
    return f"${value:.2f}"


def _signed_money(value):
    if value == 0:
        return "$0.00"
    return ("+" if value > 0 else "−") + _money(abs(value))


def _signed_percent(value):
    if value == 0:
        return "0%"
    return ("+" if value > 0 else "−") + f"{abs(value):.0f}%"


def _distance_miles(subject, venue):
    if not subject or not venue or subject.latitude is None or venue.latitude is None:
        return None
    meters = distance_meters(subject.latitude, subject.longitude, venue.latitude, venue.longitude)
    return round(meters / METERS_PER_MILE, 1) if meters is not None else None


def _plural(count, singular, plural=None):
    return singular if count == 1 else (plural or f"{singular}s")


def _evidence_summary(direct_count, similar_count, farthest):
    parts = []
    if direct_count:
        parts.append(f"{direct_count} {_plural(direct_count, 'direct match')}")
    if similar_count:
        parts.append(f"{similar_count} {_plural(similar_count, 'similar match')}")
    if farthest is not None:
        parts.append(f"{farthest:.1f} mi farthest comparison")
    return " · ".join(parts)


def _calculation(prices, reference, reliable):
    if not prices or reference is None:
        return ""
    if len(prices) == 1:
        return f"One observed price {_money(prices[0])}; no median is shown."
    if len(prices) <= 3:
        values = " and ".join(_money(price) for price in prices)
        label = "typical nearby price" if reliable else "provisional reference"
        return f"{values} → {label} {_money(reference)}"
    label = "typical nearby price" if reliable else "provisional reference"
    return f"{len(prices)} observed prices → {label} {_money(reference)}"


def _match_rows(dish, subject, venues_by_name, local_miles):
    matches = []
    seen_venues = set()
    for match in dish.get("matches") or []:
        strength = match.get("strength") or match.get("match")
        # The code matcher deliberately keeps loose candidates for auditability,
        # but does not use them in its price median. Keep that same boundary in
        # the owner presentation so a weak candidate cannot become a reference.
        if strength == "loose":
            continue
        price = match.get("price")
        if price is None:
            continue
        price = Decimal(str(price))
        if price <= 0:
            continue
        venue_name = match.get("venue", "")
        venue = venues_by_name.get(venue_name)
        if venue_name in seen_venues:
            continue
        seen_venues.add(venue_name)
        miles = _distance_miles(subject, venue)
        match_type = "direct" if strength in ("exact", "direct") else "similar"
        matches.append({
            "venue": venue_name,
            "dish": match.get("name") or match.get("dish") or "Comparable dish",
            "price": price,
            "match_type": match_type,
            "kind": "Direct match" if match_type == "direct" else "Similar dish",
            "miles": miles,
            "local": miles is not None and miles <= local_miles,
            "distant": miles is not None and miles > local_miles,
            "why": " ".join(match.get("shared") or []) or match.get("reason", ""),
        })
    matches.sort(key=lambda item: (item["distant"], item["miles"] is None, item["miles"] if item["miles"] is not None else 999, item["match_type"] != "direct", item["venue"]))
    return matches


def row_for_dish(dish, subject, venues_by_name, *, local_miles=LOCAL_MILES_DEFAULT, menu_order=0):
    """Build the owner-facing view model for one stored comparison row."""
    matches = _match_rows(dish, subject, venues_by_name, local_miles)
    prices = [match["price"] for match in matches]
    direct_count = sum(match["match_type"] == "direct" for match in matches)
    similar_count = len(matches) - direct_count
    distances = [match["miles"] for match in matches if match["miles"] is not None]
    farthest = max(distances) if distances else None
    distant = any(match["distant"] for match in matches)
    own_price = dish.get("price")
    if own_price is not None:
        own_price = Decimal(str(own_price))
        if own_price <= 0:
            own_price = None

    valid_count = len(prices)
    reference = Decimal(str(median(prices))) if prices and own_price is not None else None
    reliable = bool(valid_count >= RELIABLE_COMPARISONS and direct_count == valid_count and not distant and own_price is not None)
    if not prices or own_price is None:
        status_key = "no_usable"
    elif reliable and abs(own_price - reference) / reference > IN_LINE:
        status_key = "strong"
    elif reliable:
        status_key = "within_range"
    else:
        status_key = "directional"

    gap_amount = own_price - reference if own_price is not None and reference is not None else None
    gap_percent = (gap_amount / reference * 100) if gap_amount is not None and reference else None
    position = _position(own_price, reference) if own_price is not None and reference is not None else None
    status_label = STATUS_LABEL[status_key]
    if reference is None:
        reference_label = "No observed reference"
        reference_display = "—"
        observed_reference_display = "—"
    elif reliable:
        reference_label = "Typical nearby price"
        reference_display = _money(reference)
        observed_reference_display = f"{_money(min(prices))}–{_money(max(prices))}"
    elif len(prices) == 1:
        reference_label = "Observed reference"
        reference_display = _money(prices[0])
        observed_reference_display = _money(prices[0])
    else:
        reference_label = "Provisional reference"
        reference_display = _money(reference)
        observed_reference_display = f"{_money(min(prices))}–{_money(max(prices))}"

    if gap_amount is None or gap_percent is None:
        gap_display = "—"
        gap_phrase = "No usable price comparison"
    else:
        direction = "below" if gap_amount < 0 else "above" if gap_amount > 0 else "in line"
        gap_display = f"{_signed_money(gap_amount)} / {_signed_percent(gap_percent)}"
        gap_phrase = "In line" if direction == "in line" else f"{_money(abs(gap_amount))} / {abs(gap_percent):.0f}% {direction}"

    return {
        "key": dish.get("tag", ""),
        "detail_id": f"pg-detail-{menu_order}",
        "name": dish.get("name", ""),
        "category": (dish.get("section") or "Other").strip() or "Other",
        "menu_order": menu_order,
        "price": own_price,
        "median": reference if reliable else None,
        "reference_price": reference,
        "reference_label": reference_label,
        "reference_display": reference_display,
        "observed_reference_display": observed_reference_display,
        "low": min(prices) if prices else None,
        "high": max(prices) if prices else None,
        "position": position,
        "pill": status_label,
        "status_key": status_key,
        "confidence_status": status_label,
        "display_label": status_label,
        "review_priority": STATUS_RANK[status_key],
        "valid_comparison_count": valid_count,
        "direct_match_count": direct_count,
        "similar_match_count": similar_count,
        "farthest_comparison_distance": farthest,
        "peer_count": valid_count,
        "few": valid_count < RELIABLE_COMPARISONS,
        "gap_amount": gap_amount,
        "gap_percent": gap_percent,
        "gap_pct": abs(float(gap_percent / 100)) if gap_percent is not None else 0.0,
        "gap_text": _signed_money(gap_amount) if gap_amount is not None else "—",
        "gap_display": gap_display,
        "gap_phrase": gap_phrase,
        "observed_range": observed_reference_display,
        "evidence_summary": _evidence_summary(direct_count, similar_count, farthest),
        "warning": "Not enough clean local matches for a reliable market median. Use this as a directional reference." if status_key == "directional" else "",
        "calculation": _calculation(prices, reference, reliable),
        "peers": matches,
        "local_count": sum(match["local"] for match in matches),
        "trend": {},
        "watched": False,
    }


def rows_from_comparison(data, subject, *, local_miles=LOCAL_MILES_DEFAULT):
    """Return every subject-menu dish from the stored comparison result."""
    if not data:
        return []
    venues_by_name = {venue.name: venue for venue in data.get("competitors", [])}
    return [
        row_for_dish(dish, subject, venues_by_name, local_miles=local_miles, menu_order=index)
        for index, dish in enumerate(data.get("result", {}).get("dishes", []))
    ]


def view_sets(rows):
    """Build the four owner views without changing the underlying row order."""
    rows = list(rows)
    review_rows = sorted(
        (row for row in rows if row["status_key"] == "strong"),
        key=lambda row: (-row["direct_match_count"], -abs(float(row["gap_percent"] or 0)), -abs(float(row["gap_amount"] or 0)), row["menu_order"]),
    )
    within_rows = [row for row in rows if row["status_key"] == "within_range"]
    directional_rows = [row for row in rows if row["status_key"] == "directional"]
    groups = []
    by_category = {}
    for row in sorted(rows, key=lambda item: item["menu_order"]):
        category = row["category"]
        group = by_category.get(category)
        if group is None:
            group = {"name": category, "rows": []}
            by_category[category] = group
            groups.append(group)
        group["rows"].append(row)
    return {"review_rows": review_rows, "within_rows": within_rows, "directional_rows": directional_rows, "all_groups": groups}
