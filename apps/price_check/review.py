"""Reconcile the two saved passes against the actual menu rows. No provider calls."""
import re
from collections import defaultdict

from django.db import transaction

from apps.menu_analysis.services.dish_compare import PRICE_CLASS, _cut, _ounces, _portion_ok
from apps.market_data.services.prices import comparison_price
from . import llm_match, services
from .models import PriceMatch


def assess(match, rows):
    index = {key: (venue, item) for key, venue, item in rows}
    agreed = {d["owner_row"]: d for d in llm_match.agreed(match)["dishes"]}
    proposals = defaultdict(dict)
    for number, answer in enumerate((match.answer, match.second_answer), 1):
        for dish in (answer or {}).get("dishes", []):
            for rival in dish.get("matches") or []:
                proposals[dish["owner_row"]].setdefault(rival["row"], number)
    dishes, choices, skipped = [], [], []
    for key, _, item in rows:
        if not key.startswith("S."):
            continue
        dish = agreed.get(key, {})
        kept = {m["row"]: m for m in dish.get("matches", [])}
        accepted = []
        possible = []
        for tag, source in proposals[key].items():
            if tag not in index or not tag.startswith("V"):
                skipped.append((item.name, tag, "Unknown rival row"))
                continue
            venue, peer = index[tag]
            item_price, peer_price = comparison_price(item), comparison_price(peer)
            if not item_price or not peer_price:
                skipped.append((item.name, peer.name, "Missing price"))
                continue
            low, high = PRICE_CLASS
            if not low * item_price <= peer_price <= high * item_price:
                skipped.append((item.name, peer.name, "Outside price range"))
                continue
            if tag in kept:
                accepted.append(kept[tag])
            else:
                possible.append((tag, venue, peer, source))
        used = {index[m["row"]][0].pk for m in accepted}
        for tag, venue, peer, source in sorted(possible, key=lambda p: p[0] not in match.approved.get(key, [])):
            if venue.pk in used:
                skipped.append((item.name, peer.name, "Already using this restaurant"))
                continue
            approved = tag in match.approved.get(key, [])
            choices.append({"owner": key, "row": tag, "name": item.name, "price": item_price,
                            "venue": venue.name, "dish": peer.name, "other": peer_price,
                            "description": peer.description, "approved": approved, "pass": source})
            if approved:
                used.add(venue.pk)
                accepted.append({"row": tag, "match": "similar", "reason": "Approved by owner"})
        dishes.append({"owner_row": key, "matches": accepted, "note": dish.get("note", "")})
    return {"dishes": dishes}, choices, skipped


@transaction.atomic
def decide(restaurant, match_id, owner, row, approve):
    match = PriceMatch.objects.select_for_update().filter(restaurant=restaurant, pk=match_id, status="complete").first()
    rows = services.menu_rows(restaurant)
    if not match or llm_match.display_match(restaurant, rows)[0] != match:
        return False
    _, choices, _ = assess(match, rows)
    if not any(c["owner"] == owner and c["row"] == row and c["approved"] != approve for c in choices):
        return False
    selected = match.approved.setdefault(owner, [])
    if approve:
        selected.append(row)
    else:
        selected.remove(row)
    match.save(update_fields=["approved"])
    return True


def _role(item):
    section = item.category.casefold().strip()
    for role, terms in (("starter", r"apps?|appetizers?|starters?|small plates?"),
                        ("side", r"sides?|side dishes"), ("dessert", r"desserts?|sweets?"),
                        ("kids", r"kids?'?s?( menu)?|children's menu"), ("special", r"happy hour")):
        if re.fullmatch(terms, section):
            return role
    return ""


def _compatible(item, peer):
    """Reject obvious differences in preparation before using a shared protein."""
    forms = (r"benedicts?", r"egg rolls?", r"wings?", r"salads?", r"bowls?", r"chips", r"eggs?",
             r"corned beef", r"happy hour", r"cakes?", r"burgers?", r"marsala", r"black cod", r"breakfast",
             r"bento", r"fried rice", r"poke", r"cauliflower", r"meatloaf", r"chicken", r"veggie",
             r"dip", r"pasta", r"fish tacos?", r"steakhouse salad")
    for pattern in forms:
        token = rf"\b{pattern}\b"
        if bool(re.search(token, item.name, re.I)) != bool(re.search(token, peer.name, re.I)):
            return False
    a, b = _cut(item.name), _cut(peer.name)
    if a and b:
        return a == b
    # Require a shared dish word as well as the upstream ingredient test.
    def words(text):
        aliases = {"ribeye": "steak", "sirloin": "steak", "striploin": "steak",
                   "prawn": "shrimp", "prawns": "shrimp", "yellowfin": "ahi",
                   "cheeseburger": "burger", "burgers": "burger"}
        return {aliases.get(w, w) for w in re.findall(r"[a-z]+", text.casefold())
                if len(w) > 2 and w not in {"the", "and", "with", "grilled", "fried", "fresh", "house", "wild"}}

    return bool(words(item.name) & words(peer.name))


def extend_fallback(restaurant, rows, result):
    """Reprice only displayed peers. Never count missing prices or multiple dishes per venue."""
    def name(item):
        return " ".join(item.name.casefold().split()).strip("* ")

    candidates = defaultdict(set)
    for dish in result["dishes"]:
        for match in dish["matches"]:
            if match["price"] and match["strength"] != "loose":
                candidates[dish["name"], dish["price"]].add((match["venue"], match["name"], match["price"]))

    by_name, by_price = defaultdict(dict), defaultdict(dict)
    for tag, venue, item in rows:
        price = comparison_price(item)
        if tag.startswith("V") and price:
            by_name[name(item)][tag] = item
            by_price[venue.name, item.name, price][tag] = item
    dishes = []
    for tag, _, item in rows:
        if not tag.startswith("S."):
            continue
        matches = []
        eligible = by_name[name(item)].copy()
        owner_price = comparison_price(item)
        for key in sorted(candidates[item.name, owner_price]):
            eligible.update(by_price[key])
        for other, peer in eligible.items():
            exact = name(item) == name(peer)
            if _role(item) != _role(peer) or (not exact and not _compatible(item, peer)):
                continue
            if not _portion_ok(_ounces(item.name, item.description), _ounces(peer.name, peer.description)):
                continue
            matches.append({"row": other, "match": "exact" if exact else "similar",
                            "reason": "Same dish name" if exact else "Similar dish and ingredients"})
        dishes.append({"owner_row": tag, "matches": matches if owner_price else []})
    return llm_match.as_result(restaurant, {"dishes": dishes}, result, rows)
