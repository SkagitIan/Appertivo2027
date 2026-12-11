"""Generate Specials: a few special ideas from what the kitchen has on hand.

One capped AI call through AIGateway. A short synchronous call from the owner's request (about one page of output),
the one exception to "long provider work runs as jobs". Identical asks are answered from the saved result.
"""
import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.workspace.feedback import feedback_text
from apps.workspace.menu_source import local_context, restaurant_menu

from .models import SpecialRequest

PROMPT_VERSION = "specials_v1"
MAX_INGREDIENTS_CHARS = 1200
MAX_MENU_ITEMS_IN_PROMPT = 40

SCHEMA = {"type": "object", "properties": {"ideas": {"type": "array", "items": {"type": "object", "properties": {
    "name": {"type": "string"}, "description": {"type": "string"}, "price": {"type": ["number", "null"]},
    "uses": {"type": "array", "items": {"type": "string"}}, "why": {"type": "string"}},
    "required": ["name", "description", "price", "uses", "why"], "additionalProperties": False}}},
    "required": ["ideas"], "additionalProperties": False}


class SpecialsRefused(Exception):
    """A readable reason the request was not sent (shown to the owner)."""


def _limit(name, default):
    return getattr(settings, "SPECIALS", {}).get(name, default)


def clean_ingredients(text):
    return re.sub(r"\s+", " ", (text or "").replace("\x00", "")).strip()


def input_hash(ingredients, notes, feedback=""):
    """Identical asks are answered from the saved result; new thumbs change the hash so the next ask can use them."""
    return hashlib.sha256(f"{PROMPT_VERSION}|{ingredients.lower()}|{notes.lower()}|{feedback}".encode()).hexdigest()


def requests_today(organization):
    since = timezone.now() - timedelta(days=1)
    return SpecialRequest.objects.filter(restaurant__organization=organization, created_at__gte=since).exclude(ai_request_id="").count()


def build_prompt(restaurant, ingredients, notes, menu, local, feedback=""):
    items = menu["items"][:MAX_MENU_ITEMS_IN_PROMPT]
    menu_lines = "\n".join(f"- {i['name']}" + (f" (${i['price']})" if i["price"] else "") for i in items) or "(menu not available)"
    prices = sorted(float(i["price"]) for i in menu["items"] if i["price"])
    price_hint = f"Their menu prices run from ${prices[0]:.0f} to ${prices[-1]:.0f}; the median is ${prices[len(prices) // 2]:.0f}." if prices else "No menu prices are known; use null for price."
    parts = [
        f"Restaurant: {restaurant.name}" + (f", {restaurant.cuisine} cuisine" if restaurant.cuisine else "") + (f", in {', '.join(x for x in (restaurant.city, restaurant.region) if x)}" if restaurant.city else ""),
        f"Ingredients on hand (written by the owner):\n{ingredients}",
    ]
    if notes:
        parts.append(f"Owner's note: {notes}")
    parts.append(f"Their current menu:\n{menu_lines}\n{price_hint}")
    if local:
        parts.append("Regional profile: what this area is known for, grows and eats (from sourced research); fit the specials to where the restaurant is: " + "; ".join(local))
    if feedback:
        parts.append(feedback)
    parts.append("Suggest 3 specials the kitchen could run tonight. Build each mainly from the ingredients on hand, and do not repeat a dish already on the menu. "
                 "For each: a short name, a one or two sentence menu description a guest would read, a suggested price in dollars in line with the menu (null if unknown), "
                 "the owner's ingredients it uses, and one sentence on why it should sell. Do not invent ingredients the owner did not list beyond pantry basics (oil, salt, butter, flour, stock).")
    return "\n\n".join(parts)


def _clean_ideas(payload):
    ideas = payload.get("ideas") if isinstance(payload, dict) else None
    if not isinstance(ideas, list):
        raise ValueError("The response did not contain an ideas list.")
    cleaned = []
    for idea in ideas[:5]:
        if not isinstance(idea, dict) or not str(idea.get("name", "")).strip():
            continue
        try:
            price = Decimal(str(idea.get("price"))).quantize(Decimal(".01")) if idea.get("price") not in (None, "") else None
        except (InvalidOperation, ValueError):
            price = None
        if price is not None and not (Decimal("0") < price < Decimal("500")):
            price = None
        cleaned.append({"name": str(idea["name"]).strip()[:120], "description": str(idea.get("description", "")).strip()[:500],
                        "price": str(price) if price is not None else "", "why": str(idea.get("why", "")).strip()[:300],
                        "uses": [str(u).strip()[:60] for u in (idea.get("uses") or []) if str(u).strip()][:10]})
    if not cleaned:
        raise ValueError("The response had no usable ideas.")
    return cleaned


def preview(restaurant, ingredients, notes=""):
    """Everything a call would send, with no spending."""
    ingredients, notes = clean_ingredients(ingredients), clean_ingredients(notes)[:300]
    menu = restaurant_menu(restaurant)
    prompt = build_prompt(restaurant, ingredients, notes, menu, local_context(restaurant), feedback_text(restaurant.organization))
    existing = SpecialRequest.objects.filter(restaurant=restaurant, input_hash=input_hash(ingredients, notes, feedback_text(restaurant.organization))).exclude(ideas=[]).first()
    return {"prompt_chars": len(prompt), "menu_source": menu["source"], "menu_items": len(menu["items"]), "cached": existing is not None,
            "ai_calls": 0 if existing else 1, "used_today": requests_today(restaurant.organization), "daily_cap": _limit("MAX_PER_DAY", 10)}


def generate_specials(restaurant, ingredients, notes="", *, user=None, gateway=None):
    """Return a saved SpecialRequest. Raises SpecialsRefused with a readable reason when it will not spend."""
    ingredients, notes = clean_ingredients(ingredients), clean_ingredients(notes)[:300]
    if len(ingredients) < 3:
        raise SpecialsRefused("List a few ingredients you have on hand.")
    if len(ingredients) > MAX_INGREDIENTS_CHARS:
        raise SpecialsRefused(f"Keep the ingredient list under {MAX_INGREDIENTS_CHARS} characters.")
    digest = input_hash(ingredients, notes, feedback_text(restaurant.organization))
    existing = SpecialRequest.objects.filter(restaurant=restaurant, input_hash=digest).exclude(ideas=[]).first()
    if existing:
        return existing, True
    if requests_today(restaurant.organization) >= _limit("MAX_PER_DAY", 10):
        raise SpecialsRefused("You've used today's special drafts. Try again tomorrow.")
    menu = restaurant_menu(restaurant)
    prompt = build_prompt(restaurant, ingredients, notes, menu, local_context(restaurant), feedback_text(restaurant.organization))
    result = (gateway or AIGateway()).generate(
        prompt, task_category="structured", response_schema=SCHEMA, max_output_tokens=_limit("MAX_OUTPUT_TOKENS", 1500),
        system_instruction="You are a pragmatic restaurant chef helping an independent owner. Be specific and realistic. Never invent facts about the restaurant.",
        user=user, organization=restaurant.organization, restaurant=restaurant)
    payload = result.get("structured_output") or json.loads(result.get("text") or "{}")
    ideas = _clean_ideas(payload)
    record = SpecialRequest.objects.create(restaurant=restaurant, created_by=user, ingredients=ingredients, notes=notes, input_hash=digest,
                                           ideas=ideas, menu_source=menu["source"], ai_request_id=str(result.get("request_id", ""))[:64])
    return record, False
