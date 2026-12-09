import hashlib
import json
import re

from django.db import transaction
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.competitive_analysis.models import EvidenceRecord, Menu, MenuItem

MENU_SCHEMA = {"type": "object", "properties": {"restaurant_name": {"type": "string"}, "items": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "category": {"type": "string"}, "description": {"type": "string"}, "price": {"type": ["number", "null"]}, "price_text": {"type": "string"}, "ingredients": {"type": "array", "items": {"type": "string"}}, "modifiers": {"type": "array", "items": {"type": "string"}}}, "required": ["name", "category", "description", "price", "price_text", "ingredients", "modifiers"], "additionalProperties": False}}}, "required": ["restaurant_name", "items"], "additionalProperties": False}


def clean_menu_text(text, limit=120000):
    return re.sub(r"\x00", "", text or "").strip()[:limit]


@transaction.atomic
def acquire_menu(restaurant, raw_text, *, source_kind="manual", source_name="", source_url="", user=None, organization=None, gateway=None):
    """Use OpenAI to write owner-submitted items into the canonical Menu/MenuItem tables."""
    raw_text = clean_menu_text(raw_text)
    result = (gateway or AIGateway()).generate(
        "Return the restaurant menu as structured JSON. Preserve every distinct sellable item, section, listed price, description, modifiers, and explicit ingredients.\n\nMENU SOURCE:\n" + raw_text,
        task_category="structured", response_schema=MENU_SCHEMA,
        system_instruction="Extract every menu item. Never invent prices. Use an empty string when a field is absent.",
        user=user, organization=organization, restaurant=restaurant,
    )
    payload = result.get("structured_output") or json.loads(result.get("text") or "{}")
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("The menu response did not contain an items list.")
    normalized = [_normalize_item(item) for item in items if isinstance(item, dict) and str(item.get("name", "")).strip()]
    now = timezone.now()
    source_url = source_url or f"https://app.appertivo.com/owner-menus/{restaurant.pk}"
    content_hash = hashlib.sha256(json.dumps(normalized, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    evidence = EvidenceRecord.objects.create(restaurant=restaurant, provider="owner", source_type="owner_submitted_menu", source_url=source_url, domain="menu", observed_at=now, extraction_method="openai_structured", classification=EvidenceRecord.Classification.REPORTED, verification_status=EvidenceRecord.Verification.UNREVIEWED, may_store_content=True, may_send_to_ai=True, may_retain_derived=True, fact_key="menu_items", fact_value=normalized, excerpt=raw_text[:4000], attribution="Restaurant owner")
    menu, created = Menu.objects.get_or_create(restaurant=restaurant, source_url=source_url, sales_channel="owner_submitted", content_hash=content_hash, defaults={"source_evidence": evidence, "name": source_name[:200] or "Owner menu", "observed_at": now, "status": "observed", "extraction_method": "openai_structured"})
    if not created:
        evidence.delete()
        menu.observed_at = now
        menu.save(update_fields=["observed_at"])
        return menu
    for index, item in enumerate(normalized):
        MenuItem.objects.create(menu=menu, section=item["category"], original_name=item["name"], normalized_category=item["category"].lower(), description=item["description"], base_price=item["price"], modifiers=item["modifiers"], product_type="menu_item", duplicate_key=hashlib.sha256(f"{item['name']}|{item['category']}|{item['price']}|{index}".encode()).hexdigest(), verification_status="owner_submitted", extraction_confidence=1)
    return menu


def _normalize_item(item):
    try:
        price = float(item.get("price")) if item.get("price") is not None else None
    except (TypeError, ValueError):
        price = None
    return {"name": str(item.get("name", "")).strip()[:300], "category": str(item.get("category", "Uncategorized")).strip()[:120], "description": str(item.get("description", "")).strip(), "price": price, "price_text": str(item.get("price_text", "")).strip()[:80], "ingredients": [str(v).strip() for v in item.get("ingredients", []) if str(v).strip()], "modifiers": [str(v).strip() for v in item.get("modifiers", []) if str(v).strip()]}
