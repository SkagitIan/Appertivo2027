"""Price a new dish: "what do nearby rivals charge for a fish sandwich?"

The model reads the rival menus (rows Vk.n from `services.menus_text`, the restaurant's own rows left out) and the words the owner typed, and
picks the rows that are the same kind of dish (names vary: cod sandwich, fish po'boy). CODE reads the stored prices and does the arithmetic.
Only rivals within `MAX_MILES` (20) are sent and shown. Guards in code: unknown row ids and rows without a stored price are dropped; one price per rival (exact match first, then the price closest to the median); with 3 or more places, a price under half or over double the median is shown but marked an outlier and left out of
the range. Never recommends a price; an optional price the owner is considering is only placed against the rivals. Nothing here calls a provider
except through AIGateway in `execute`.
"""
import hashlib
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.menu_analysis.services import dish_compare as dc
from apps.price_check import prompts, services
from apps.price_check.models import DishQuery

MAX_QUERY_CHARS = 120
MAX_NOTE_CHARS = 300


KINDS = ("exact", "similar", "related")
CLOSE_ENOUGH = 3  # with fewer same or similar dishes than this, related ones count toward the typical price too


def _limit(name, default):
    return getattr(settings, "PRICE_CHECK_DISH_QUERY", {}).get(name, default)


def clean(text, size):
    return re.sub(r"\s+", " ", (text or "")).strip()[:size]


def max_miles():
    return _limit("MAX_MILES", 20)


def near_groups(restaurant, rows=None):
    """Rival groups ("V3") whose restaurant is within `max_miles` of this one. Unknown distance counts as too far."""
    from apps.price_check import owner

    near = {}
    for tag, venue, _ in (services.menu_rows(restaurant) if rows is None else rows):
        group = tag.split(".")[0]
        if group.startswith("V") and group not in near:
            miles = owner.miles_between(restaurant.venue, venue)
            near[group] = miles is not None and miles <= max_miles()
    return {g for g, ok in near.items() if ok}


def rivals_text(restaurant):
    """The rival part of the stored menus (priced food rows, drinks left out) for restaurants within `max_miles`, or ''."""
    text = services.menus_text(restaurant)
    at = text.find("RIVAL ")
    if at < 0:
        return ""
    near = near_groups(restaurant)
    blocks = [b for b in text[at:].split("\n\n") if b.startswith("RIVAL ") and b.split(":")[0].split()[1] in near]
    return "\n\n".join(blocks)


def ask_text(query, notes=""):
    return f'THE OWNER WANTS TO PRICE THIS NEW DISH: "{clean(query, MAX_QUERY_CHARS)}"' + (f'\nTheir notes: "{clean(notes, MAX_NOTE_CHARS)}"' if clean(notes, MAX_NOTE_CHARS) else "")


def full_prompt(restaurant, query, notes=""):
    """Menus first and the owner's words last, so the long part is the same between searches."""
    return rivals_text(restaurant) + "\n\n" + ask_text(query, notes) + "\n\n" + prompts.FIND_INSTRUCTION


def input_hash(restaurant, query, notes=""):
    return hashlib.sha256((f"{prompts.FIND_VERSION}|{_limit('REASONING', 'medium')}\n" + full_prompt(restaurant, query, notes).lower()).encode()).hexdigest()


def saved_answer(restaurant, query, notes=""):
    return DishQuery.objects.filter(restaurant=restaurant, status=DishQuery.Status.COMPLETE, input_hash=input_hash(restaurant, query, notes)).first()


def plan(restaurant, query, notes=""):
    """What searching this dish would do (no calls): reused, or one call of about this many input tokens."""
    text = full_prompt(restaurant, query, notes)
    tokens = (len(text) + len(prompts.FIND_SYSTEM)) // 4
    reused = saved_answer(restaurant, query, notes) is not None
    return {"query": clean(query, MAX_QUERY_CHARS), "rival_rows": sum(1 for line in text.splitlines() if re.match(r"V\d+\.\d+ \|", line)),
            "reuses_saved_answer": reused, "calls": 0 if reused else 1, "approx_input_tokens": tokens,
            "input_token_limit": _limit("MAX_INPUT_TOKENS", 120000), "within_limit": tokens <= _limit("MAX_INPUT_TOKENS", 120000)}


def start(restaurant, query, notes="", *, user=None):
    """Queue one search. Returns (DishQuery or None, reason). Refused when the words are empty or too short, there are no rival menus,
    the text is over the token limit, the organization's daily limit is used up, or a search is already running; reuses an identical saved answer."""
    query, notes = clean(query, MAX_QUERY_CHARS), clean(notes, MAX_NOTE_CHARS)
    if len(query) < 3:
        return None, "Type the name of the dish."
    if not rivals_text(restaurant):
        return None, "No rival menus have been read yet."
    saved = saved_answer(restaurant, query, notes)
    if saved:
        return saved, "Reused the saved answer for this search."
    info = plan(restaurant, query, notes)
    if not info["within_limit"]:
        return None, f"The menus are about {info['approx_input_tokens']} tokens; the limit is {info['input_token_limit']}."
    if DishQuery.objects.filter(restaurant=restaurant, status__in=[DishQuery.Status.PENDING, DishQuery.Status.RUNNING]).exists():
        return None, "A search is already running."
    since = timezone.now() - timezone.timedelta(days=1)
    if DishQuery.objects.filter(restaurant__organization=restaurant.organization, created_at__gte=since).count() >= _limit("MAX_PER_DAY", 10):
        return None, "The daily limit for dish searches is used up."
    record = DishQuery.objects.create(restaurant=restaurant, created_by=user, text=query, notes=notes, input_hash=input_hash(restaurant, query, notes),
                                      approx_input_tokens=info["approx_input_tokens"])
    if _limit("DISPATCH", "queue") == "inline":
        execute(record.pk)
        record.refresh_from_db()
    else:
        from apps.price_check.tasks import run_dish_query_job

        run_dish_query_job.defer(query_id=record.pk)
    return record, "Queued the search."


def execute(query_id, *, gateway=None):
    """Job body: one capped call. The answer is kept as is and checked when read (`result`)."""
    record = DishQuery.objects.select_related("restaurant").get(pk=query_id)
    if record.status != DishQuery.Status.PENDING:
        return record
    record.status = DishQuery.Status.RUNNING
    record.save(update_fields=["status"])
    try:
        out = (gateway or AIGateway()).generate(
            full_prompt(record.restaurant, record.text, record.notes), task_category="structured", response_schema=prompts.FIND_SCHEMA,
            system_instruction=prompts.FIND_SYSTEM, max_output_tokens=_limit("MAX_OUTPUT_TOKENS", 16000), reasoning_effort=_limit("REASONING", "medium"),
            timeout=_limit("TIMEOUT", 600), organization=record.restaurant.organization, restaurant=record.restaurant, user=record.created_by)
        answer = out.get("structured_output")
        if answer is None:
            answer = json.loads(out.get("text") or "{}")
        record.answer = answer
        record.ai_request_id = str(out.get("request_id") or "")[:64]
        if out.get("estimated_cost_usd") is not None:
            record.estimated_cost_usd = Decimal(str(out["estimated_cost_usd"]))
        record.status = DishQuery.Status.COMPLETE
    except Exception as exc:
        record.error, record.status = f"{type(exc).__name__}: {exc}"[:500], DishQuery.Status.FAILED
    record.finished_at = timezone.now()
    record.save()
    return record


def result(restaurant, answer, candidate_price=None, exclude=(), rows=None):
    """The model's picks priced by code: one entry per rival (exact first, then the price closest to the median), the median and range of the
    prices that are not outliers, and where an optional price the owner is considering would sit. Prices come from the stored menu rows.
    Only restaurants within `max_miles` count, and `exclude` is a list of row ids the owner removed from the suggestions."""
    from apps.price_check import owner

    stored = services.menu_rows(restaurant) if rows is None else rows
    near = near_groups(restaurant, stored)
    rows = {tag: (venue, item) for tag, venue, item in stored
            if not tag.startswith("S.") and tag.split(".")[0] in near and tag not in set(exclude)}
    picked, dropped = [], []
    for match in (answer or {}).get("matches") or []:
        found = rows.get(match.get("row"))
        if found is None:
            dropped.append((match.get("row"), "row not found"))
            continue
        venue, item = found
        if not item.price_min:
            dropped.append((match["row"], "no stored price"))
            continue
        kind = match.get("match") if match.get("match") in KINDS else "related"
        picked.append({"row": match["row"], "venue": venue, "dish": item.name, "price": Decimal(item.price_min), "match": kind, "reason": match.get("reason", ""),
                       "price_note": "" if re.fullmatch(r"\s*\$?\s*[\d,.]+\s*", item.price_text or "") else " ".join(item.price_text.split()),
                       "source": item.source_url if item.source_url.startswith(("http://", "https://")) else "", "read_at": item.menu.extracted_at,
                       "uploaded": item.menu.origin == "owner",
                       "description": " ".join((item.description or "").split())[:140]})
    everything = [m["price"] for m in picked]
    middle = Decimal(str(median(everything))) if everything else None
    by_venue = {}
    for m in picked:  # one price per rival: the closest kind of dish first, then the price closest to the middle of all picked prices
        key = m["venue"].pk
        rank = (KINDS.index(m["match"]), abs(m["price"] - middle))
        if key not in by_venue or rank < by_venue[key][0]:
            by_venue[key] = (rank, m)
    places = [m for _, m in by_venue.values()]
    close = [m for m in places if m["match"] != "related"]
    with_related = len(close) < CLOSE_ENOUGH and len(close) < len(places)
    basis = places if with_related else close
    mid = Decimal(str(median([m["price"] for m in basis]))) if basis else None
    for m in places:
        m["counted"] = with_related or m["match"] != "related"
        m["outlier"] = bool(m["counted"] and len(basis) >= 3 and mid and not (mid / 2 <= m["price"] <= mid * 2))
        m["miles"] = owner.miles_between(restaurant.venue, m["venue"])
        m["venue_name"], m["venue_id"] = m["venue"].name, m["venue"].pk
    places.sort(key=lambda m: (KINDS.index(m["match"]), m["price"]))
    used = [m for m in places if m["counted"] and not m["outlier"]]
    usable = [m["price"] for m in used]
    typical = Decimal(str(median(usable))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if usable else None
    out = {"places": [{k: v for k, v in m.items() if k != "venue"} for m in places], "peers": len(usable), "low": min(usable) if usable else None,
           "high": max(usable) if usable else None, "median": typical, "basis": next((k for k in KINDS if any(m["match"] == k for m in used)), "similar"),
           "includes_related": with_related, "close": len(close),
           "dropped": dropped, "note": (answer or {}).get("note", ""), "candidate": None, "position": None}
    if candidate_price is not None and typical:
        price = Decimal(str(candidate_price))
        out["candidate"], out["position"] = price, dc._position(price, typical)
    return out


def summary(record, candidate_price=None):
    """Plain-text lines for the terminal."""
    data = result(record.restaurant, record.answer, candidate_price, exclude=record.removed)
    lines = [f'"{record.text}": {data["peers"]} place(s)' + (f", median ${data['median']}, range ${data['low']} to ${data['high']} ({data['basis']})" if data["median"] else "")]
    for m in data["places"]:
        lines.append(f"  {m['match'][:3]} ${m['price']} {m['venue_name']}: {m['dish']}" + (f" ({m['miles']} mi)" if m["miles"] is not None else "") + (" [outlier]" if m["outlier"] else "") + f" - {m['reason']}")
    if data["position"]:
        lines.append(f"  ${data['candidate']} would sit {data['position']} the typical price")
    if data["dropped"]:
        lines.append(f"  dropped: {data['dropped']}")
    return lines


def remove_row(record, row):
    """The owner removes one suggestion. Only a row the model picked can be removed."""
    picked = {m.get("row") for m in (record.answer or {}).get("matches") or []}
    if row in picked and row not in record.removed:
        record.removed = [*record.removed, row]
        record.save(update_fields=["removed"])
    return record
