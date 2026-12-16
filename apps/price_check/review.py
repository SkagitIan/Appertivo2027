"""Reconcile the two saved passes against the actual menu rows. No provider calls."""
from collections import defaultdict

from django.db import transaction

from apps.menu_analysis.services.dish_compare import PRICE_CLASS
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
            if not item.price_min or not peer.price_min:
                skipped.append((item.name, peer.name, "Missing price"))
                continue
            low, high = PRICE_CLASS
            if not low * item.price_min <= peer.price_min <= high * item.price_min:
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
            choices.append({"owner": key, "row": tag, "name": item.name, "price": item.price_min,
                            "venue": venue.name, "dish": peer.name, "other": peer.price_min,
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


def extend_fallback(restaurant, rows, result):
    """Keep existing ingredient comparisons and cover other sections by name and serving role."""
    import re

    def key(item):
        name = " ".join(item.name.casefold().split())
        section = item.category.casefold().strip()
        for role, terms in (("starter", r"apps?|appetizers?|starters?|small plates?"),
                            ("side", r"sides?|side dishes"), ("dessert", r"desserts?|sweets?"),
                            ("kids", r"kids?'?s?( menu)?|children's menu")):
            if re.fullmatch(terms, section):
                section = role
                break
        return name, section

    peers = defaultdict(list)
    for tag, _, item in rows:
        if tag.startswith("V") and item.price_min:
            peers[key(item)].append({"row": tag, "match": "exact", "reason": "Same dish name and section"})
    existing = defaultdict(list)
    for dish in result["dishes"]:
        existing[(dish["name"], dish["price"])].append(dish)
    additions, retained = [], []
    for tag, _, item in rows:
        if not tag.startswith("S."):
            continue
        prior = existing[(item.name, item.price_min or None)]
        if prior and prior[0]["status"] == "compared":
            retained.append({**prior.pop(0), "tag": tag})
        else:
            additions.append({"owner_row": tag, "matches": peers[key(item)] if item.price_min else []})
    extra = llm_match.as_result(restaurant, {"dishes": additions}, result, rows)
    extra["dishes"] = retained + extra["dishes"]
    extra["compared"] += len(retained)
    return extra
