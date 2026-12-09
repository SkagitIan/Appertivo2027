import json
import re

from django.db import transaction

from apps.ai_engine.services.gateway import AIGateway
from .models import MenuHouseFile

MENU_SCHEMA = {
    "type": "object",
    "properties": {
        "restaurant_name": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "category": {"type": "string"},
                    "description": {"type": "string"},
                    "price": {"type": ["number", "null"]},
                    "price_text": {"type": "string"},
                    "ingredients": {"type": "array", "items": {"type": "string"}},
                    "modifiers": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "category", "description", "price", "price_text", "ingredients", "modifiers"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["restaurant_name", "items"],
    "additionalProperties": False,
}


def clean_menu_text(text, limit=120000):
    text = re.sub(r"\x00", "", text or "")
    return text.strip()[:limit]


def _fallback_items(text):
    """Keep manual intake useful when OpenAI is unavailable in local development."""
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line or len(line) < 2:
            continue
        match = re.match(r"(.+?)(?:\s+\$\s?(\d+(?:\.\d{1,2})?))?$", line)
        name = match.group(1).strip() if match else line
        price = float(match.group(2)) if match and match.group(2) else None
        if len(name) <= 120:
            items.append({"name": name, "category": "Uncategorized", "description": "", "price": price, "price_text": f"${price:.2f}" if price is not None else "", "ingredients": [], "modifiers": []})
    return {"restaurant_name": "", "items": items}


@transaction.atomic
def acquire_menu(restaurant, raw_text, *, source_kind="manual", source_name="", source_url="", user=None, organization=None, gateway=None):
    """Normalize one menu into the restaurant's reusable house file.

    Any site feature can call this service; it owns no delivery-specific logic.
    """
    raw_text = clean_menu_text(raw_text)
    house_file, _ = restaurant.menu_house_file.select_for_update().get_or_create(restaurant=restaurant)
    house_file.source_kind, house_file.source_name, house_file.source_url = source_kind, source_name[:255], source_url
    house_file.raw_text, house_file.status, house_file.error_message = raw_text, MenuHouseFile.Status.DRAFT, ""
    try:
        result = (gateway or AIGateway()).generate(
            _prompt(raw_text), task_category="structured", response_schema=MENU_SCHEMA,
            system_instruction="Extract every menu item. Never invent prices. Use an empty string when a field is absent.",
            user=user, organization=organization, restaurant=restaurant,
        )
        payload = result.get("structured_output") or json.loads(result.get("text") or "{}")
        provider, model, request_id = result.get("provider", "openai"), result.get("model", ""), result.get("request_id", "")
    except Exception as exc:
        house_file.status = MenuHouseFile.Status.FAILED
        house_file.error_message = str(exc)[:1000]
        house_file.save()
        raise
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("The menu response did not contain an items list.")
    payload["items"] = [_normalize_item(item) for item in items if isinstance(item, dict) and str(item.get("name", "")).strip()]
    house_file.normalized_menu, house_file.provider, house_file.model, house_file.request_id = payload, provider, model, request_id
    house_file.status = MenuHouseFile.Status.READY
    house_file.save()
    return house_file


def _prompt(raw_text):
    return "Return the restaurant menu as structured JSON. Preserve every distinct sellable item, section, listed price, description, modifiers, and explicit ingredients.\n\nMENU SOURCE:\n" + raw_text


def _normalize_item(item):
    price = item.get("price")
    try:
        price = float(price) if price is not None else None
    except (TypeError, ValueError):
        price = None
    return {"name": str(item.get("name", "")).strip()[:300], "category": str(item.get("category", "Uncategorized")).strip()[:120], "description": str(item.get("description", "")).strip(), "price": price, "price_text": str(item.get("price_text", "")).strip()[:80], "ingredients": [str(v).strip() for v in item.get("ingredients", []) if str(v).strip()], "modifiers": [str(v).strip() for v in item.get("modifiers", []) if str(v).strip()]}

