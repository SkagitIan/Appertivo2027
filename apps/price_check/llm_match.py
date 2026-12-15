"""The model picks which rival dishes match the restaurant's dishes; code reads the prices and does the arithmetic.

`compare(restaurant, answer)` takes the model's answer (rows `dishes: [{owner_row, matches: [{row, match}]}]`, see
`services.menus_text`) and returns rows shaped like the code-only comparison. Nothing here calls a provider.
Guards in code, whatever the model says: an unknown row id is dropped; "exact" needs the same named cut and a similar stated size
(otherwise it is shown as similar); a rival price under half or over double the restaurant's price is left out; one price per rival
restaurant (the exact match first, then the closest in price); prices come from the stored numeric price, never from the model.
"""
from decimal import Decimal
from statistics import median

from apps.menu_analysis.services import dish_compare as dc
from apps.price_check import services


def _price(item):
    return Decimal(item.price_min) if item.price_min else None


def compare(restaurant, answer):
    rows = {tag: (venue, item) for tag, venue, item in services.menu_rows(restaurant)}
    out, dropped = [], []
    for dish in (answer or {}).get("dishes") or []:
        owned = rows.get(dish.get("owner_row"))
        if owned is None or not dish.get("owner_row", "").startswith("S."):
            dropped.append((dish.get("owner_row"), "owner row not found"))
            continue
        _, own_item = owned
        own_price, own_cut = _price(own_item), dc._cut(own_item.name)
        own_ounces = dc._ounces(own_item.name, own_item.description)
        by_venue = {}
        for match in dish.get("matches") or []:
            found = rows.get(match.get("row"))
            if found is None or match["row"].startswith("S."):
                dropped.append((match.get("row"), "row not found"))
                continue
            venue, item = found
            price = _price(item)
            if price is None:
                dropped.append((match["row"], "no stored price"))
                continue
            if own_price and not (dc.PRICE_CLASS[0] * own_price <= price <= dc.PRICE_CLASS[1] * own_price):
                dropped.append((match["row"], f"price ${price} is a different class from ${own_price}"))
                continue
            kind = match.get("match") if match.get("match") in ("exact", "similar") else "similar"
            if kind == "exact" and ((own_cut and dc._cut(item.name) != own_cut) or not dc._portion_ok(own_ounces, dc._ounces(item.name, item.description))):
                kind = "similar"
            entry = {"venue": venue.name, "dish": item.name, "price": price, "match": kind, "reason": match.get("reason", "")}
            held = by_venue.get(venue.pk)
            closeness = abs(price - own_price) if own_price else Decimal(0)
            if held is None or (kind == "exact", -closeness) > (held["match"] == "exact", -held["_gap"]):
                by_venue[venue.pk] = {**entry, "_gap": closeness}
        matches = sorted(by_venue.values(), key=lambda m: (m["match"] != "exact", m["price"]))
        prices = [m["price"] for m in matches]
        has_exact = any(m["match"] == "exact" for m in matches)
        row = {"name": own_item.name, "price": own_price, "basis": "exact" if has_exact else "similar", "peers": len(matches),
               "low": min(prices) if prices else None, "high": max(prices) if prices else None,
               "median": Decimal(str(median(prices))) if prices else None, "matches": matches, "note": dish.get("note", "")}
        row["position"] = dc._position(own_price, row["median"]) if own_price and prices else None
        out.append(row)
    return {"dishes": out, "dropped": dropped}
