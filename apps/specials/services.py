"""Generate Specials: the owner lists what is on hand and we recommend ONE special to run tonight.

Two capped AI calls in a background job (queue `openai`):
  1. a chef brainstorms ~6 candidates from the restaurant's real context,
  2. a second pass scores every candidate on fixed points; CODE adds the weights and picks the winner.
Checked in code: dishes already on the menu are dropped, prices are kept near the menu's own prices, tags are normalized.
Identical asks (same context, feedback and trends month) are answered from the saved result with no call.
"""
import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.market_data.services import trends
from apps.workspace.feedback import feedback_text
from apps.workspace.menu_source import local_context, restaurant_menu
from apps.workspace.restaurant_context import profile_text

from . import prompts
from .models import SavedSpecial, SpecialRequest

PROMPT_VERSION = prompts.PROMPT_VERSION
MAX_INGREDIENTS_CHARS = 1200
MAX_MENU_ITEMS_IN_PROMPT = 60
MAX_TREND_LINES = 14
MAX_CANDIDATES = 8


class SpecialsRefused(Exception):
    """A readable reason the request was not sent (shown to the owner)."""


def _limit(name, default):
    return getattr(settings, "SPECIALS", {}).get(name, default)


def clean_ingredients(text):
    return re.sub(r"\s+", " ", (text or "").replace("\x00", "")).strip()


def requests_this_week(organization):
    since = timezone.now() - timedelta(days=7)
    return SpecialRequest.objects.filter(restaurant__organization=organization, created_at__gte=since).exclude(ai_calls=0).count()


def _norm(name):
    return re.sub(r"[^a-z0-9 ]", "", (name or "").lower()).strip()


MAX_SAVED_IN_PROMPT = 25
MAX_SHOWN_IN_PROMPT = 40


def _saved_names(restaurant):
    return list(restaurant.saved_specials.values_list("name", flat=True)[:MAX_SAVED_IN_PROMPT])


def _shown_names(restaurant):
    """Specials we already recommended to this restaurant and the owner did not save (newest first)."""
    saved = {_norm(n) for n in restaurant.saved_specials.values_list("name", flat=True)}
    out = []
    for req in restaurant.special_requests.filter(status="complete").order_by("-created_at")[:MAX_SHOWN_IN_PROMPT]:
        if req.ideas and _norm(req.ideas[0]["name"]) not in saved and req.ideas[0]["name"] not in out:
            out.append(req.ideas[0]["name"])
    return out


def previous_names(restaurant):
    """Every special name already suggested or saved: a new answer must not repeat any of them."""
    return {_norm(n) for n in _saved_names(restaurant) + _shown_names(restaurant)}


def _liked_lines(restaurant):
    saved = list(restaurant.saved_specials.all()[:MAX_SAVED_IN_PROMPT])
    lines = []
    if saved:
        lines.append("SAVED by the owner (they like this direction; do not suggest these again): " + "; ".join(
            f'"{s.name}"' + (f" [{', '.join(s.tags)}]" if s.tags else "") for s in saved))
    shown = _shown_names(restaurant)
    if shown:
        lines.append("ALREADY SUGGESTED earlier and NOT saved (the owner passed; do not suggest these or close variants): " + "; ".join(f'"{n}"' for n in shown))
    return lines


def _trend_lines(profile):
    if profile is None:
        return []
    items = [t for t in (profile.findings or []) if t.get("momentum") != "fading"]
    items.sort(key=lambda t: (t.get("momentum") != "rising", t.get("basis") != "sourced"))
    return [f"- {t['label']} ({t.get('kind', '')}, {t.get('momentum', '')}): {t.get('detail', '')[:160]}" for t in items[:MAX_TREND_LINES]]


def context_for(restaurant, ingredients, notes=""):
    """Everything both calls see. Stored data only."""
    menu = restaurant_menu(restaurant)
    today = timezone.localdate()
    parts = [f"TODAY: {today:%A, %B %d, %Y}.", profile_text(restaurant)]
    items = menu["items"][:MAX_MENU_ITEMS_IN_PROMPT]
    menu_lines = "\n".join(f"- {i['name']}" + (f" (${i['price']})" if i["price"] else "") for i in items) or "(menu not available: avoid guessing the concept beyond the profile)"
    prices = sorted(float(i["price"]) for i in menu["items"] if i["price"])
    hint = f"Menu prices run from ${prices[0]:.0f} to ${prices[-1]:.0f}; the median is ${prices[len(prices) // 2]:.0f}." if prices else "No menu prices are known; use null for price."
    parts.append(f"CURRENT MENU (do not repeat any of these dishes):\n{menu_lines}\n{hint}")
    on_hand = f"ON HAND (written by the owner):\n{ingredients}" if ingredients else "ON HAND: the owner listed nothing, so assume everything on the current menu's ingredient list is on hand."
    parts.append(on_hand + (f"\nOwner's note for tonight: {notes}" if notes else ""))
    local = local_context(restaurant)
    if local:
        parts.append("LOCAL AND SEASONAL (sourced regional research for this town): " + "; ".join(local))
    profile = trends.current()
    lines = _trend_lines(profile)
    if lines:
        parts.append(f"NATIONAL FOOD TRENDS ({profile.period}; use only what truly fits this concept):\n" + "\n".join(lines))
    liked = _liked_lines(restaurant)
    if liked:
        parts.append("\n".join(liked))
    feedback = feedback_text(restaurant.organization)
    if feedback:
        parts.append(feedback)
    return {"text": "\n\n".join(parts), "key_text": "\n\n".join(parts), "menu": menu, "trend_period": profile.period if profile else "", "feedback": feedback}


def input_hash(context_text):
    return hashlib.sha256(f"{PROMPT_VERSION}|{context_text.lower()}".encode()).hexdigest()


def preview(restaurant, ingredients, notes=""):
    """Everything a run would send, with no spending."""
    ingredients, notes = clean_ingredients(ingredients), clean_ingredients(notes)[:300]
    ctx = context_for(restaurant, ingredients, notes)
    existing = SpecialRequest.objects.filter(restaurant=restaurant, input_hash=input_hash(ctx["key_text"]), status="complete").exclude(ideas=[]).first()
    return {"prompt_chars": len(ctx["text"]), "menu_source": ctx["menu"]["source"], "menu_items": len(ctx["menu"]["items"]),
            "trend_period": ctx["trend_period"], "cached": existing is not None, "ai_calls": 0 if existing else 2, "image_calls": 0 if existing or not _limit("IMAGES", True) else 1,
            "used_this_week": requests_this_week(restaurant.organization), "weekly_cap": _limit("MAX_PER_WEEK", 20)}


def create_request(restaurant, ingredients, notes="", *, user=None):
    """Checks every cap before anything is queued. Returns (request, reused)."""
    ingredients, notes = clean_ingredients(ingredients), clean_ingredients(notes)[:300]
    if len(ingredients) > MAX_INGREDIENTS_CHARS:
        raise SpecialsRefused(f"Keep the ingredient list under {MAX_INGREDIENTS_CHARS} characters.")
    ctx = context_for(restaurant, ingredients, notes)
    max_chars = _limit("MAX_INPUT_CHARS", 40000)
    if len(ctx["text"]) > max_chars:
        raise SpecialsRefused("That is more context than we can send in one go. Shorten the ingredient list.")
    digest = input_hash(ctx["key_text"])
    base = dict(restaurant=restaurant, created_by=user, ingredients=ingredients, notes=notes, input_hash=digest, prompt_version=PROMPT_VERSION,
                menu_source=ctx["menu"]["source"], trend_period=ctx["trend_period"], estimated_input_chars=len(ctx["text"]))
    earlier = SpecialRequest.objects.filter(restaurant=restaurant, input_hash=digest, status="complete").exclude(ideas=[]).first()
    if earlier:
        ready = earlier.image_status == "ready"
        return SpecialRequest.objects.create(**base, status="complete", ideas=earlier.ideas, judge=earlier.judge, finished_at=timezone.now(),
                                             image=earlier.image if ready else None, image_status="ready" if ready else "", image_prompt=earlier.image_prompt), True
    if requests_this_week(restaurant.organization) >= _limit("MAX_PER_WEEK", 20):
        raise SpecialsRefused("You've used this week's special searches. Try again in a few days.")
    return SpecialRequest.objects.create(**base), False


def start(record):
    """Queue the job; paid calls never happen inside a web request."""
    if record.status != SpecialRequest.Status.PENDING:
        return record
    if _limit("DISPATCH", "queue") == "inline":
        return execute(record.pk)

    def defer():
        from apps.specials.tasks import run_special_job

        run_special_job.defer(request_id=record.pk)

    transaction.on_commit(defer)
    return record


def generate_specials(restaurant, ingredients, notes="", *, user=None, gateway=None):
    """Create and run in this process (management command and tests). Returns (request, reused)."""
    record, reused = create_request(restaurant, ingredients, notes, user=user)
    if not reused:
        record = execute(record.pk, gateway=gateway)
    return record, reused


def _call(gateway, text, instruction, system, schema, record, tokens):
    result = gateway.generate(
        text + "\n\n" + instruction, task_category="structured", response_schema=schema, system_instruction=system,
        max_output_tokens=tokens, timeout=_limit("TIMEOUT", 300), organization=record.restaurant.organization, restaurant=record.restaurant, user=record.created_by)
    out = result.get("structured_output")
    if out is None:
        out = json.loads(result.get("text") or "{}")
    usage = {"model": result.get("model"), "estimated_cost_usd": result.get("estimated_cost_usd"), "request_id": result.get("request_id"), **(result.get("usage") or {})}
    return out, usage


def _price(value, prices):
    try:
        price = Decimal(str(value)).quantize(Decimal(".01")) if value not in (None, "") else None
    except (InvalidOperation, ValueError):
        return ""
    if price is None or price <= 0 or price >= 500:
        return ""
    if prices:  # keep it near the menu's own prices
        low, high = Decimal(str(min(prices))) * Decimal("0.6"), Decimal(str(max(prices))) * Decimal("1.2")
        price = min(max(price, low), high).quantize(Decimal(".01"))
    return str(price)


def _tags(raw):
    out = []
    for tag in raw or []:
        tag = re.sub(r"[^a-z0-9 \-]", "", str(tag).lower()).strip()[:30]
        if tag and tag not in out:
            out.append(tag)
    return out[:SavedSpecial.MAX_TAGS]


def clean_candidates(payload, menu, exclude=frozenset()):
    """Drop what we cannot trust: empty names, dishes already on the menu, duplicates. Prices stay near the menu's."""
    raw = payload.get("candidates") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise ValueError("The response did not contain a candidates list.")
    on_menu = {_norm(i["name"]) for i in menu["items"]} | set(exclude)
    prices = [float(i["price"]) for i in menu["items"] if i["price"]]
    seen, out = set(), []
    for c in raw[:MAX_CANDIDATES]:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name", "")).strip()[:120]
        key = _norm(name)
        if not key or key in on_menu or key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "description": str(c.get("description", "")).strip()[:500], "price": _price(c.get("price"), prices),
                    "uses": [str(u).strip()[:60] for u in (c.get("uses") or []) if str(u).strip()][:10],
                    "extras": [str(u).strip()[:60] for u in (c.get("extras") or []) if str(u).strip()][:6],
                    "why": str(c.get("margin_rationale", "")).strip()[:300], "kitchen_note": str(c.get("kitchen_note", "")).strip()[:300],
                    "fit": str(c.get("fit", "")).strip()[:300], "tags": _tags(c.get("tags")),
                    "image_prompt": str(c.get("image_prompt", "")).strip()[:1500]})
    if not out:
        raise ValueError("The response had no new candidates (all were repeats of your menu, saved or earlier specials).")
    return out


def rank(candidates, judged):
    """Add the judge's scores to each candidate; CODE computes the weighted total and the winner. Unscored candidates rank last."""
    by_name = {_norm(s.get("name")): s for s in (judged.get("scores") if isinstance(judged, dict) else None) or [] if isinstance(s, dict)}
    top = 5 * sum(prompts.WEIGHTS.values())
    for c in candidates:
        s = by_name.get(_norm(c["name"]))
        if s:
            scores = {}
            for p in prompts.POINTS:
                try:
                    scores[p] = min(5, max(1, int(s.get(p))))
                except (TypeError, ValueError):
                    scores[p] = 1
            c["scores"] = scores
            c["total"] = round(100 * sum(scores[p] * w for p, w in prompts.WEIGHTS.items()) / top)
        else:
            c["scores"], c["total"] = {}, 0
    ranked = sorted(candidates, key=lambda c: -c["total"])  # stable: ties keep the chef's order
    for i, c in enumerate(ranked):
        c["recommended"] = i == 0
    return ranked


def execute(request_id, *, gateway=None):
    """Job body: brainstorm, judge, rank in code. Never starts a second run for the same row."""
    record = SpecialRequest.objects.select_related("restaurant").get(pk=request_id)
    if record.status != SpecialRequest.Status.PENDING:
        return record
    record.status = SpecialRequest.Status.RUNNING
    record.save(update_fields=["status"])
    gateway = gateway or AIGateway()
    try:
        ctx = context_for(record.restaurant, record.ingredients, record.notes)
        usage = {}
        record.ai_calls = 1  # counted before the call so a failure still shows the attempt
        record.save(update_fields=["ai_calls"])
        payload, usage["ideate"] = _call(gateway, ctx["text"], prompts.IDEATE_INSTRUCTION, prompts.IDEATE_SYSTEM, prompts.CANDIDATES_SCHEMA, record, _limit("MAX_OUTPUT_TOKENS", 16000))
        candidates = clean_candidates(payload, ctx["menu"], previous_names(record.restaurant))
        judged = {}
        if len(candidates) > 1:
            record.ai_calls = 2
            record.save(update_fields=["ai_calls"])
            listing = json.dumps([{k: c[k] for k in ("name", "description", "price", "uses", "extras", "why", "kitchen_note", "fit")} for c in candidates], ensure_ascii=False)
            try:
                judged, usage["judge"] = _call(gateway, ctx["text"] + "\n\nCANDIDATES:\n" + listing, prompts.JUDGE_INSTRUCTION, prompts.JUDGE_SYSTEM, prompts.JUDGE_SCHEMA, record, _limit("MAX_OUTPUT_TOKENS", 16000))
            except Exception as exc:  # the brainstorm is still worth showing; the first candidate is recommended
                record.error = f"Judge pass failed ({type(exc).__name__}); showing the chef's first pick."[:500]
                judged = {}
        record.ideas = rank(candidates, judged)
        record.judge = {k: str(judged.get(k, ""))[:400] for k in ("verdict", "watch_out", "runner_up_note")} if judged else {}
        record.usage = usage
        record.ai_request_id = str((usage.get("ideate") or {}).get("request_id") or "")[:64]
        record.status = SpecialRequest.Status.COMPLETE
        record.image_prompt = record.ideas[0].get("image_prompt", "")
        if _limit("IMAGES", True) and record.image_prompt:
            record.image_status = "pending"
    except Exception as exc:
        record.error = f"{type(exc).__name__}: {exc}"[:500]
        record.status = SpecialRequest.Status.FAILED
    record.finished_at = timezone.now()
    record.save()
    if record.image_status == "pending":
        start_image(record, gateway=gateway)
    return record


def start_image(record, *, gateway=None, model=None):
    """Queue the photo job so the recommendation shows right away and the image is filled in when ready."""
    if _limit("DISPATCH", "queue") == "inline":
        return make_image(record.pk, gateway=gateway, model=model)

    def defer():
        from apps.specials.tasks import run_image_job

        run_image_job.defer(request_id=record.pk, model=model)

    transaction.on_commit(defer)
    return record


def make_image(request_id, *, gateway=None, model=None):
    """Job body: ONE image for ONE request (never a second one), from the prompt the chef wrote. A failure leaves the card without a photo."""
    record = SpecialRequest.objects.select_related("restaurant").get(pk=request_id)
    if record.image_status != "pending" or not record.image_prompt:
        return record
    record.image_status = "generating"
    record.save(update_fields=["image_status"])
    try:
        result = (gateway or AIGateway()).generate_image(
            record.image_prompt, model=model or _limit("IMAGE_MODEL", "gpt-image-1.5"), size=_limit("IMAGE_SIZE", "1536x1024"), quality=_limit("IMAGE_QUALITY", "medium"),
            organization=record.restaurant.organization, restaurant=record.restaurant, user=record.created_by)
        if not isinstance(result.get("bytes"), (bytes, bytearray)) or not result["bytes"]:
            raise ValueError("No image data.")
        record.image, record.image_status = bytes(result["bytes"]), "ready"
    except Exception as exc:
        record.image_status = "failed"
        record.error = (record.error + f" Photo failed ({type(exc).__name__}).").strip()[:500]
    record.save(update_fields=["image", "image_status", "error"])
    return record
