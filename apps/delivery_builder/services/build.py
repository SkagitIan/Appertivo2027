"""Build my delivery menu: one capped AI call over the owner's menu, guest reviews and nearby competitor menus.

The call is judged (margin signal, how well it travels, guest proof, competitor fit) by the model and checked in code:
dish names must be on the owner's menu, add-ons are never menu items, risky-to-travel dishes are never "on", evidence ids
must exist in the data pack, and suggested prices stay near the owner's own printed prices (none when there are none).
Provider work runs as a job, never in the web request.
"""
import difflib
import hashlib
import json
import re
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.delivery_builder import prompts
from apps.delivery_builder.models import DeliveryBuild
from apps.market_synthesis.services.pack import approx_tokens, build_pack
from apps.review_analysis.services.runner import competitors_for_restaurant
from apps.workspace.feedback import with_feedback
from apps.workspace.menu_source import restaurant_menu

ADDON_CATEGORIES = {"add-ons", "add ons", "addons", "extras", "sauces", "modifiers", "add-ons & extras"}
ADDON_NAME = re.compile(r"^(add|extra|side of|sub)\b", re.I)
MARGIN_POINTS = {"high": 3, "medium": 2, "low": 1}
FORMAT_WORDS = {"baked", "bake", "bowl", "wrap", "cup", "tray", "soup", "salad", "pasta", "box", "kit", "bites", "tart", "toast", "stew", "plate", "and", "with", "the", "a", "of"}


class BuildRefused(Exception):
    """A readable reason the build was not started (shown to the owner)."""


def limits():
    return getattr(settings, "DELIVERY_BUILDER", {})


def _limit(name, default):
    return limits().get(name, default)


def _norm(name):
    name = re.sub(r"\s*[—–-]\s*\$?\d[\d.,]*\s*$", "", name or "")  # "Last Call Burger — $16" -> "Last Call Burger"
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def _words(name):
    return {w for w in re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split() if w not in FORMAT_WORDS and len(w) > 2}


def repeats_a_dish(idea_name, dish_names):
    """A "new" idea that shares two or more key words with an existing dish is that dish in a new format, not a new dish."""
    words = _words(idea_name)
    return any(len(words & _words(dish)) >= 2 for dish in dish_names)


def score(entry):
    """Delivery ranking: margin signal, guest favorites (a strong reason to carry a dish), and how well it travels."""
    return MARGIN_POINTS.get(entry["margin"], 0) + (3 if entry["guest_praise"] else 0) + {"great": 1, "ok": 0}.get(entry["travels"], 0)


def is_addon(name, category=""):
    return bool(ADDON_NAME.match((name or "").strip())) or (category or "").strip().lower() in ADDON_CATEGORIES


def builds_today(organization):
    since = timezone.now() - timedelta(days=1)
    return DeliveryBuild.objects.filter(restaurant__organization=organization, created_at__gte=since, ai_calls__gt=0).count()


GENERIC_TYPES = {"point_of_interest", "establishment", "food", "service", "restaurant", "store"}
SERVICE_LABELS = {"dineIn": "dine-in", "takeout": "takeout", "delivery": "delivery", "reservable": "takes reservations", "servesBreakfast": "serves breakfast",
                  "servesBrunch": "serves brunch", "servesLunch": "serves lunch", "servesDinner": "serves dinner", "servesBeer": "beer", "servesWine": "wine",
                  "servesCocktails": "cocktails", "servesVegetarianFood": "vegetarian options", "goodForGroups": "good for groups", "goodForChildren": "good for children",
                  "outdoorSeating": "outdoor seating", "goodForWatchingSports": "good for watching sports", "liveMusic": "live music"}


def _text(value):
    return value.get("text", "") if isinstance(value, dict) else (value or "")


def profile_text(restaurant):
    """What kind of restaurant this is, from the saved Google Places details (stored data only), so the model judges and invents for the right kind of place."""
    venue = restaurant.venue
    p = (venue.places_normalized if venue else None) or {}
    lines = [f"Name: {restaurant.name}"]
    place = ", ".join(x for x in (restaurant.city, restaurant.region) if x) or (venue.city if venue else "")
    if place:
        lines.append(f"Location: {place}")
    if restaurant.cuisine:
        lines.append(f"Cuisine (owner-entered): {restaurant.cuisine}")
    kind = _text(p.get("primary_type_display_name")) or (venue.primary_type if venue else "")
    if kind:
        lines.append(f"Google lists it as: {kind}")
    types = [t.replace("_", " ") for t in (p.get("types") or []) if t not in GENERIC_TYPES][:6]
    if types:
        lines.append("Google place types: " + ", ".join(types))
    level = str(p.get("price_level") or "").replace("PRICE_LEVEL_", "").replace("_", " ").lower()
    rng = p.get("price_range") or {}
    low, high = (rng.get("startPrice") or {}).get("units"), (rng.get("endPrice") or {}).get("units")
    if level or low:
        lines.append("Price level: " + (level or "unknown") + (f"; guests typically spend about ${low} to ${high} per person (Google's range)" if low and high else ""))
    if p.get("rating"):
        lines.append(f"Google rating: {p['rating']} from {p.get('user_rating_count')} reviews")
    summary = _text(p.get("editorial_summary"))
    if summary:
        lines.append(f"Google's description: {summary}")
    flags = p.get("service_attributes") or {}
    on = [SERVICE_LABELS[k] for k, v in flags.items() if v is True and k in SERVICE_LABELS]
    off = [SERVICE_LABELS[k] for k in ("dineIn", "takeout", "delivery") if flags.get(k) is False]
    if on:
        lines.append("Offers: " + ", ".join(on))
    if off:
        lines.append("Does not offer: " + ", ".join(off))
    return "\n".join(lines)


def context_for(restaurant):
    """The data the model sees, read from stored data only. Raises BuildRefused when there is nothing to judge."""
    menu = restaurant_menu(restaurant)
    if not menu["items"]:
        raise BuildRefused("We need your menu first. Paste it below or use the one from your website.")
    if restaurant.venue_id is None:
        raise BuildRefused("We need your restaurant's Google details first. Finish setting up your restaurant.")
    competitors = competitors_for_restaurant(restaurant)
    pack = build_pack(restaurant.venue, competitors)
    text = "RESTAURANT PROFILE (the SUBJECT; from Google Places, stored):\n" + profile_text(restaurant) + "\n\n" + pack["text"]
    ids = set(pack["index"])
    if menu["source"] == "owner":  # the owner's own menu wins over the website reading for the subject's dishes
        rows = []
        for number, item in enumerate(menu["items"], start=1):
            price = f"${item['price']}" if item["price"] else "price not listed"
            rows.append(f"O{number} | {item['name']} | {item['category'] or ''} | {price} | {(item['description'] or '')[:300]}")
        text += "\n\nOWNER'S CURRENT MENU (O rows; the SUBJECT's own dishes):\n" + "\n".join(rows)
        ids |= {f"O{n}" for n in range(1, len(menu["items"]) + 1)}
    text = with_feedback(text, restaurant.organization)
    return {"text": text, "ids": ids, "menu": menu, "competitors": len(competitors)}


def _hash(context_text):
    return hashlib.sha256(f"{prompts.PROMPT_VERSION}|{context_text}".encode()).hexdigest()


def estimate(restaurant):
    """Free preview: size against the cap, builds left today, and whether an identical build already exists."""
    context = context_for(restaurant)
    tokens = approx_tokens(context["text"]) + approx_tokens(prompts.SYSTEM)
    key = _hash(context["text"])
    earlier = DeliveryBuild.objects.filter(input_hash=key, status=DeliveryBuild.Status.COMPLETE).order_by("-created_at").first()
    return {"approx_input_tokens": tokens, "token_cap": _limit("MAX_INPUT_TOKENS", 120000), "within_cap": tokens <= _limit("MAX_INPUT_TOKENS", 120000),
            "builds_left_today": max(0, _limit("MAX_PER_DAY", 3) - builds_today(restaurant.organization)), "already_built": earlier, "input_hash": key,
            "competitors": context["competitors"], "menu_source": context["menu"]["source"], "planned_ai_calls": 0 if earlier else 1}


def create_build(restaurant, user=None):
    """Checks every cap before anything is queued. An identical earlier build is reused with no AI call."""
    info = estimate(restaurant)
    if not info["within_cap"]:
        raise BuildRefused("This restaurant's data is larger than we can analyze in one go. We've noted it for the team.")
    earlier = info["already_built"]
    build = DeliveryBuild.objects.create(restaurant=restaurant, created_by=user, prompt_version=prompts.PROMPT_VERSION, menu_source=info["menu_source"],
                                         input_hash=info["input_hash"], estimated_input_tokens=info["approx_input_tokens"])
    if earlier:
        build.result, build.usage, build.reused_from = earlier.result, earlier.usage, earlier
        build.status, build.finished_at = DeliveryBuild.Status.COMPLETE, timezone.now()
        build.save()
        return build
    if info["builds_left_today"] <= 0:
        build.delete()
        raise BuildRefused("You've reached today's limit for delivery menu builds. Try again tomorrow.")
    return build


def start(build):
    """Queue the build; the paid call never happens inside a web request."""
    if build.status != DeliveryBuild.Status.PENDING:
        return build
    if limits().get("DISPATCH", "queue") == "inline":
        return execute(build.pk)

    def defer():
        from apps.delivery_builder.tasks import run_build_job

        run_build_job.defer(build_id=build.pk)

    transaction.on_commit(defer)
    return build


def execute(build_id, *, caller=None):
    """Job body: one AI call, checked in code. Never starts a second call for the same row."""
    build = DeliveryBuild.objects.select_related("restaurant").get(pk=build_id)
    if build.status != DeliveryBuild.Status.PENDING:
        return build
    build.status = DeliveryBuild.Status.RUNNING
    build.save(update_fields=["status"])
    try:
        context = context_for(build.restaurant)
        if _hash(context["text"]) != build.input_hash:
            build.input_hash = _hash(context["text"])  # stored data changed after queueing: judge what is stored now
        build.ai_calls = 1  # counted before the call, so a failure still shows the attempt
        build.save(update_fields=["ai_calls", "input_hash"])
        if caller:
            output, usage = caller(context["text"]), {}
        else:
            result = AIGateway().generate(
                context["text"] + "\n\n" + prompts.INSTRUCTION, task_category="structured", system_instruction=prompts.SYSTEM, response_schema=prompts.SCHEMA,
                organization=build.restaurant.organization, restaurant=build.restaurant, user=build.created_by,
                max_output_tokens=_limit("MAX_OUTPUT_TOKENS", 16000), timeout=_limit("TIMEOUT", 600))
            output = result.get("structured_output")
            if output is None and (result.get("text") or "").strip().startswith("{"):
                output = json.loads(result["text"])
            usage = {**(result.get("usage") or {}), "model": result.get("model"), "estimated_cost_usd": result.get("estimated_cost_usd"), "request_id": result.get("request_id")}
        build.result = check(output, context)
        build.usage = usage
        build.status = DeliveryBuild.Status.COMPLETE
    except Exception as exc:
        build.error = f"{type(exc).__name__}: {exc}"[:500]
        build.status = DeliveryBuild.Status.FAILED
    build.finished_at = timezone.now()
    build.save()
    return build


def _money(value):
    return None if value in (None, "") else str(Decimal(str(value)).quantize(Decimal("0.01")))


def _good_ids(ids, known):
    return [i for i in (ids or []) if i in known][:8]


def check(output, context):
    """Turn the model's answer into what the owner sees, dropping whatever the pack does not support."""
    if not isinstance(output, dict):
        raise ValueError("The model returned no usable answer.")
    known = context["ids"]
    menu_items = {}
    for item in context["menu"]["items"]:
        menu_items.setdefault(_norm(item["name"]), item)
    names = list(menu_items)
    on, off, seen, unmatched = [], [], set(), 0
    for row in output.get("delivery_menu") or []:
        key = _norm(row.get("name"))
        if key not in menu_items:
            close = difflib.get_close_matches(key, names, n=1, cutoff=0.85)
            key = close[0] if close else None
        if key is None:
            unmatched += 1
            continue
        item = menu_items[key]
        if key in seen or is_addon(item["name"], item["category"]):
            continue
        seen.add(key)
        decision = row.get("decision")
        if row.get("travels") == "risky":
            decision = "off"  # a dish that does not survive the trip is never "on"
        entry = {"name": item["name"], "category": item["category"] or "", "price": _money(item["price"]), "margin": row.get("margin_signal"),
                 "travels": row.get("travels"), "guest_praise": bool(row.get("guest_praise")), "why": (row.get("why") or "")[:400], "evidence": _good_ids(row.get("evidence_ids"), known)}
        (on if decision == "on" else off).append(entry)
    if not on and not off:
        raise ValueError("None of the dishes in the answer matched your menu.")
    on.sort(key=lambda e: (-score(e), -(Decimal(e["price"]) if e["price"] else Decimal(0))))
    for rank, entry in enumerate(on, start=1):
        entry["rank"], entry["best_margin"] = rank, entry["margin"] == "high"
    prices = [Decimal(str(i["price"])) for i in context["menu"]["items"] if i["price"] and not is_addon(i["name"], i["category"])]
    low, high = (min(prices), max(prices) * Decimal("1.25")) if prices else (None, None)
    ideas, repeated = [], 0
    for idea in (output.get("launch_ideas") or [])[:6]:
        if not idea.get("name") or not idea.get("built_from"):
            continue
        if repeats_a_dish(idea["name"], [i["name"] for i in context["menu"]["items"]]):
            repeated += 1
            continue
        price = idea.get("suggested_price")
        if price is None or low is None:
            price = None
        else:  # stay near the owner's own printed prices, in 50-cent steps
            clamped = min(max(Decimal(str(price)), low), high)
            price = (clamped * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / 2
        ideas.append({"name": idea["name"][:120], "description": (idea.get("description") or "")[:300], "built_from": [str(b)[:200] for b in idea["built_from"][:4]],
                      "why_margin": (idea.get("why_margin") or "")[:300], "why_travels": (idea.get("why_travels") or "")[:300], "why_here": (idea.get("why_here") or "")[:300],
                      "price": _money(price), "price_basis": (idea.get("price_basis") or "")[:200] if price is not None else "", "evidence": _good_ids(idea.get("evidence_ids"), known)})
    gaps = [{"headline": g["headline"][:120], "detail": (g.get("detail") or "")[:300], "evidence": _good_ids(g.get("evidence_ids"), known)}
            for g in (output.get("gaps") or [])[:5] if g.get("headline")]
    notes = [str(n)[:300] for n in (output.get("data_notes") or [])[:5]]
    if repeated:
        notes.append(f"{repeated} launch idea(s) were left out because they repeated a dish already on your menu.")
    if unmatched:
        notes.append(f"{unmatched} dish name(s) in the analysis were not on your menu and were left out.")
    return {"menu": on, "off": off, "ideas": ideas, "gaps": gaps, "notes": notes, "competitors": context["competitors"], "priced": bool(prices)}
