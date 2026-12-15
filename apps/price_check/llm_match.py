"""The model picks which rival dishes match the restaurant's dishes; code reads the prices and does the arithmetic.

`compare(restaurant, answer)` takes the model's answer (rows `dishes: [{owner_row, matches: [{row, match}]}]`, see
`services.menus_text`) and returns rows shaped like the code-only comparison. Nothing here calls a provider.
Guards in code, whatever the model says: an unknown row id is dropped; "exact" needs the same named cut and a similar stated size
(otherwise it is shown as similar); a rival price under half or over double the restaurant's price is left out; one price per rival
restaurant (the exact match first, then the closest in price); prices come from the stored numeric price, never from the model.
"""
import hashlib
import json
from decimal import Decimal
from statistics import median

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.menu_analysis.services import dish_compare as dc
from apps.price_check import prompts, services
from apps.price_check.models import PriceMatch


def _limit(name, default):
    return getattr(settings, "PRICE_CHECK_MATCH", {}).get(name, default)


def input_hash(restaurant):
    return hashlib.sha256((f"{prompts.VERSION}|{_limit('REASONING', 'high')}|x2\n" + services.menus_text(restaurant)).encode()).hexdigest()


STALE_MINUTES = 30


def expire_stale(restaurant):
    """A matching pass that has sat pending or running for over half an hour (a worker was restarted mid-job) is marked failed, so the page
    stops saying "working" and a new pass can start. Returns how many were closed."""
    cutoff = timezone.now() - timezone.timedelta(minutes=STALE_MINUTES)
    return PriceMatch.objects.filter(restaurant=restaurant, status__in=[PriceMatch.Status.PENDING, PriceMatch.Status.RUNNING], created_at__lt=cutoff).update(
        status=PriceMatch.Status.FAILED, error="The matching step did not finish. Try again.")


def latest_complete(restaurant):
    """The saved model answer for the menus as they are now, or None (menus changed or never run)."""
    return PriceMatch.objects.filter(restaurant=restaurant, status=PriceMatch.Status.COMPLETE, input_hash=input_hash(restaurant)).first()


def plan(restaurant):
    """What a model matching pass would do (no calls): reused, or one call of about this many input tokens."""
    text = services.menus_text(restaurant)
    tokens = (len(text) + len(prompts.INSTRUCTION) + len(prompts.SYSTEM)) // 4
    return {"reuses_saved_answer": latest_complete(restaurant) is not None, "calls": 0 if latest_complete(restaurant) else 2,
            "approx_input_tokens": tokens, "input_token_limit": _limit("MAX_INPUT_TOKENS", 120000), "within_limit": tokens <= _limit("MAX_INPUT_TOKENS", 120000)}


def start(restaurant, *, user=None):
    """Queue one matching pass for the current menus. Returns (PriceMatch or None, reason). Refused when there are no rival menus, the text is over
    the token limit, the daily limit is used up, or a pass is already running; reuses a saved answer for identical menus."""
    expire_stale(restaurant)
    text = services.menus_text(restaurant)
    if "RIVAL" not in text:
        return None, "No rival menus have been read yet."
    saved = latest_complete(restaurant)
    if saved:
        return saved, "Reused the saved matches for these menus."
    info = plan(restaurant)
    if not info["within_limit"]:
        return None, f"The menus are about {info['approx_input_tokens']} tokens; the limit is {info['input_token_limit']}."
    if PriceMatch.objects.filter(restaurant=restaurant, status__in=[PriceMatch.Status.PENDING, PriceMatch.Status.RUNNING]).exists():
        return None, "A matching pass is already running."
    since = timezone.now() - timezone.timedelta(days=1)
    if PriceMatch.objects.filter(restaurant=restaurant, created_at__gte=since).count() >= _limit("MAX_PER_DAY", 5):
        return None, "The daily limit for model matching on this restaurant is used up."
    match = PriceMatch.objects.create(restaurant=restaurant, created_by=user, input_hash=input_hash(restaurant), approx_input_tokens=info["approx_input_tokens"])
    if _limit("DISPATCH", "queue") == "inline":
        execute(match.pk)
    else:
        from apps.price_check.tasks import run_match_job

        run_match_job.defer(match_id=match.pk)
    return match, "Queued the model matching pass."


def execute(match_id, *, gateway=None):
    """Job body: two independent capped calls (the model is not repeatable); the answers are kept as is and checked when read (`agreed`, `compare`)."""
    match = PriceMatch.objects.select_related("restaurant").get(pk=match_id)
    if match.status != PriceMatch.Status.PENDING:
        return match
    match.status = PriceMatch.Status.RUNNING
    match.save(update_fields=["status"])
    try:
        text = services.menus_text(match.restaurant)
        answers, cost, request_ids = [], Decimal(0), []
        for _ in range(2):
            result = (gateway or AIGateway()).generate(
                text + "\n\n" + prompts.INSTRUCTION, task_category="structured", response_schema=prompts.SCHEMA, system_instruction=prompts.SYSTEM,
                max_output_tokens=_limit("MAX_OUTPUT_TOKENS", 40000), reasoning_effort=_limit("REASONING", "high"), timeout=_limit("TIMEOUT", 900),
                organization=match.restaurant.organization, restaurant=match.restaurant, user=match.created_by)
            answer = result.get("structured_output")
            if answer is None:
                answer = json.loads(result.get("text") or "{}")
            answers.append(answer)
            request_ids.append(str(result.get("request_id") or ""))
            if result.get("estimated_cost_usd") is not None:
                cost += Decimal(str(result["estimated_cost_usd"]))
        match.answer, match.second_answer = answers
        match.ai_request_id = ",".join(request_ids)[:64]
        match.estimated_cost_usd = cost or None
        match.status = PriceMatch.Status.COMPLETE
    except Exception as exc:
        match.error, match.status = f"{type(exc).__name__}: {exc}"[:500], PriceMatch.Status.FAILED
    match.finished_at = timezone.now()
    match.save()
    return match


def agreed(match):
    """The saved matches both passes chose. A dish pair stays only when both passes picked the same rival row for it; it is "exact"
    only when both said exact. A match with no second pass (older rows) is used as it is."""
    first, second = match.answer or {}, match.second_answer
    if not second:
        return first
    other = {d.get("owner_row"): {m.get("row"): m for m in d.get("matches") or []} for d in second.get("dishes") or []}
    dishes = []
    for dish in first.get("dishes") or []:
        theirs = other.get(dish.get("owner_row"), {})
        kept = []
        for m in dish.get("matches") or []:
            twin = theirs.get(m.get("row"))
            if twin is not None:
                both_exact = m.get("match") == "exact" and twin.get("match") == "exact"
                kept.append({**m, "match": "exact" if both_exact else "similar"})
        dishes.append({**dish, "matches": kept})
    return {"dishes": dishes}


def as_result(restaurant, answer, code_result):
    """The comparison page's result: the model's matches priced by code, in the shape of the code-only result. Dishes the model
    did not return keep the code-only status (no price on the menu, or no match)."""
    mine = {row["name"]: row for row in compare(restaurant, answer)["dishes"]}
    dishes = []
    for dish in code_result["dishes"]:
        row = mine.get(dish["name"])
        out = {**dish, "matches": [], "peers_with_match": 0, "low": None, "median": None, "high": None, "position": None, "gap": None, "gap_abs": None, "basis": "similar"}
        if dish["price"] is None:
            out["status"] = "no_price"
        elif row is None or not row["peers"]:
            out["status"] = "not_enough_matches"
        else:
            out.update(status="compared", basis=row["basis"], peers_with_match=row["peers"], low=row["low"], median=row["median"], high=row["high"],
                       position=row["position"], gap=dish["price"] - row["median"], gap_abs=abs(dish["price"] - row["median"]),
                       matches=[{"venue": m["venue"], "name": m["dish"], "price": m["price"], "strength": m["match"], "shared": [m["reason"]]} for m in row["matches"]])
        dishes.append(out)
    seen = {d["name"] for d in dishes}
    for name, row in mine.items():  # a dish the model matched that the ingredient list did not call a main meat or fish
        if name not in seen and row["peers"] and row["price"] is not None:
            dishes.append({"name": name, "section": "", "description": "", "price": row["price"], "proteins": [], "status": "compared", "basis": row["basis"],
                           "peers_with_match": row["peers"], "low": row["low"], "median": row["median"], "high": row["high"], "position": row["position"],
                           "gap": row["price"] - row["median"], "gap_abs": abs(row["price"] - row["median"]),
                           "matches": [{"venue": m["venue"], "name": m["dish"], "price": m["price"], "strength": m["match"], "shared": [m["reason"]]} for m in row["matches"]]})
    return {**code_result, "dishes": dishes, "compared": sum(1 for r in dishes if r["status"] == "compared"), "not_compared": sum(1 for r in dishes if r["status"] != "compared")}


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
