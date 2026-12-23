"""What changed between two snapshots. Code only: no provider calls, no model.

A snapshot is {"dishes": [{name, price, median, low, high, position, peers: [{venue, dish, price}]}], "places": [rival names]}.
Prices are strings (exact Decimals). A move smaller than `min_change` dollars is noise and not reported.
"""
from decimal import Decimal

MIN_CHANGE = Decimal("0.25")


def snapshot_from_rows(rows, places):
    """Build a snapshot from the Appertivo page rows (`price_check.owner.report`)."""
    dishes = []
    for row in rows:
        dishes.append({
            "name": row["name"], "price": str(row["price"]), "median": str(row["median"]), "low": str(row["low"]), "high": str(row["high"]), "position": row["position"],
            "peers": [{"venue": p["venue"], "dish": p["dish"], "price": str(p["price"])} for p in row["peers"] if p.get("price") is not None],
        })
    return {"dishes": dishes, "places": sorted(set(places))}


def _d(value):
    return Decimal(value) if value not in (None, "") else None


def _key(name):
    return " ".join(name.lower().split())


def _money(value):
    return "$" + f"{value:.2f}".rstrip("0").rstrip(".")


def compare(old, new, min_change=MIN_CHANGE):
    """The delta between two snapshots. `dishes` maps a dish key to its trend for the main list; `moves` is the readable list for the email and the page."""
    min_change = Decimal(str(min_change))
    old_dishes = {_key(d["name"]): d for d in old.get("dishes", [])}
    new_dishes = {_key(d["name"]): d for d in new.get("dishes", [])}
    trends, moves = {}, []
    for key, now in new_dishes.items():
        before = old_dishes.get(key)
        if before is None:
            trends[key] = {"dir": "new", "text": "New on your list"}
            moves.append({"type": "new_dish", "dish": now["name"], "text": f"{now['name']} now has nearby prices to compare with."})
            continue
        typical_change = _d(now["median"]) - _d(before["median"])
        own_change = _d(now["price"]) - _d(before["price"])
        direction = "up" if typical_change >= min_change else "down" if typical_change <= -min_change else "flat"
        trend = {"dir": direction, "typical_was": before["median"], "typical_now": now["median"], "own_was": before["price"], "own_now": now["price"],
                 "position_was": before["position"], "position_now": now["position"]}
        if direction != "flat":
            trend["text"] = f"Typical {'up' if direction == 'up' else 'down'} {_money(abs(typical_change))} to {_money(_d(now['median']))}"
            moves.append({"type": "typical", "dish": now["name"], "dir": direction, "was": before["median"], "now": now["median"],
                          "text": f"Typical price for {now['name']} went {'up' if direction == 'up' else 'down'} {_money(abs(typical_change))}, from {_money(_d(before['median']))} to {_money(_d(now['median']))}."})
        if abs(own_change) >= min_change:
            moves.append({"type": "own", "dish": now["name"], "was": before["price"], "now": now["price"],
                          "text": f"Your {now['name']} is {_money(_d(now['price']))}, was {_money(_d(before['price']))} when we last looked."})
        if before["position"] != now["position"]:
            label = {"below": "below", "in_line": "in line with", "above": "above"}
            moves.append({"type": "position", "dish": now["name"], "was": before["position"], "now": now["position"],
                          "text": f"{now['name']} moved from {label[before['position']]} to {label[now['position']]} nearby prices."})
            trend["moved"] = True
        old_peers = {p["venue"]: _d(p["price"]) for p in before.get("peers", [])}
        for peer in now.get("peers", []):
            was = old_peers.get(peer["venue"])
            if was is None:
                continue
            change = _d(peer["price"]) - was
            if abs(change) >= min_change:
                moves.append({"type": "rival", "dish": now["name"], "venue": peer["venue"], "was": str(was), "now": peer["price"],
                              "text": f"{peer['venue']} {'raised' if change > 0 else 'lowered'} {peer['dish']} from {_money(was)} to {_money(_d(peer['price']))}."})
        trends[key] = trend
    for key, before in old_dishes.items():
        if key not in new_dishes:
            moves.append({"type": "dropped_dish", "dish": before["name"], "text": f"{before['name']} no longer has nearby prices to compare with."})
    old_places, new_places = set(old.get("places", [])), set(new.get("places", []))
    new_rivals, gone_rivals = sorted(new_places - old_places), sorted(old_places - new_places)
    for name in new_rivals:
        moves.append({"type": "new_rival", "venue": name, "text": f"New place compared: {name}."})
    for name in gone_rivals:
        moves.append({"type": "gone_rival", "venue": name, "text": f"No longer compared: {name} (its menu or listing changed)."})
    order = {"rival": 0, "typical": 1, "own": 2, "position": 3, "new_rival": 4, "new_dish": 5, "gone_rival": 6, "dropped_dish": 7}
    moves.sort(key=lambda m: order[m["type"]])
    return {"dishes": trends, "moves": moves, "new_rivals": new_rivals, "gone_rivals": gone_rivals, "has_changes": bool(moves)}
