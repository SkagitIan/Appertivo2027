import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from django.utils import timezone

from apps.competitive_analysis.models import EvidenceRecord, Menu, MenuItem
from apps.competitive_analysis.services.policies import DataPolicyBlocked, require_provider_permission


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        value = " ".join(data.split())
        if value:
            self.parts.append(value)


def _clean(value):
    return " ".join(str(value or "").split())


def _price(value):
    if value in (None, ""):
        return None
    match = re.search(r"\d+(?:[.,]\d{1,2})?", str(value).replace(",", ""))
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(",", ".")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _menu_objects(value):
    if isinstance(value, list):
        for item in value:
            yield from _menu_objects(item)
    elif isinstance(value, dict):
        kind = value.get("@type", "")
        if isinstance(kind, list):
            kind = " ".join(kind)
        if "MenuItem" in kind:
            yield value
        for key in ("hasMenu", "hasMenuSection", "hasMenuItem", "itemListElement", "@graph"):
            if key in value:
                yield from _menu_objects(value[key])


def extract_menu_items(source_text, *, source_format="html"):
    """Extract JSON-LD menu records deterministically; retain original labels."""
    items = []
    if source_format.lower() in {"html", "text/html"}:
        scripts = re.findall(r"<script\b[^>]*type=['\"]application/ld\+json['\"][^>]*>(.*?)</script\s*>", source_text, flags=re.I | re.S)
        parser = _TextExtractor()
        parser.feed(source_text)
        for script in scripts:
            try:
                data = json.loads(script)
            except (ValueError, TypeError):
                continue
            for item in _menu_objects(data):
                items.append({"name": _clean(item.get("name")), "description": _clean(item.get("description")), "price": _price(item.get("offers", {}).get("price") if isinstance(item.get("offers"), dict) else item.get("price")), "section": "", "source_text": parser.parts[:100]})
        for line in parser.parts:
            name, separator, price_text = line.rpartition("$")
            if separator and _price(price_text) is not None and _clean(name):
                items.append({"name": _clean(name).rstrip("-• "), "description": "", "price": _price(price_text), "section": "", "source_text": line})
    else:
        for line in source_text.splitlines():
            name, separator, price_text = line.rpartition("$")
            if separator and _price(price_text) is not None and _clean(name):
                items.append({"name": _clean(name).rstrip("-• "), "description": "", "price": _price(price_text), "section": "", "source_text": line.strip()})

    unique = {}
    for item in items:
        if not item["name"]:
            continue
        key = hashlib.sha256("|".join([item["name"].casefold(), item["section"].casefold(), str(item["price"] or "")]).encode()).hexdigest()
        unique.setdefault(key, {**item, "duplicate_key": key})
    return list(unique.values())


def ingest_menu(restaurant, *, source_text, source_url, source_type="official_website", sales_channel="unknown", currency="USD", observed_at=None, job=None):
    policy = require_provider_permission(source_type, "allow_store_content")
    if not policy.allow_derived_retention:
        raise DataPolicyBlocked(f"{source_type} is blocked until derived menu data retention is permitted.")
    observed_at = observed_at or timezone.now()
    extracted = extract_menu_items(source_text)
    if not extracted:
        return None, []
    content_hash = hashlib.sha256(json.dumps(extracted, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()
    evidence = EvidenceRecord.objects.create(
        restaurant=restaurant, provider=source_type, source_type="menu", source_url=source_url,
        domain="menu", observed_at=observed_at, extraction_method="json_ld_deterministic",
        classification=EvidenceRecord.Classification.OBSERVED, verification_status=EvidenceRecord.Verification.UNREVIEWED,
        may_store_content=True, may_send_to_ai=policy.allow_ai_processing,
        may_show_in_report=policy.allow_customer_display, may_retain_derived=policy.allow_derived_retention,
        attribution=policy.attribution, expires_at=(observed_at + timedelta(days=policy.retention_days)) if policy.retention_days else None,
    )
    menu, created = Menu.objects.get_or_create(
        restaurant=restaurant, source_url=source_url, sales_channel=sales_channel, content_hash=content_hash,
        defaults={"source_evidence": evidence, "currency": currency, "observed_at": observed_at, "extraction_method": "json_ld_deterministic"},
    )
    if not created:
        evidence.delete()
        menu.observed_at = observed_at
        menu.save(update_fields=["observed_at"])
        return menu, list(menu.items.all())
    names = {}
    created = []
    for item in extracted:
        normalized_name = item["name"].casefold()
        if normalized_name in names and names[normalized_name] != item["price"]:
            names[normalized_name] = item["price"]
        else:
            names.setdefault(normalized_name, item["price"])
        row = MenuItem.objects.create(
            menu=menu, original_name=item["name"], description=item["description"],
            base_price=item["price"], currency=currency, duplicate_key=item["duplicate_key"],
            verification_status="unreviewed",
        )
        created.append(row)
    for row in created:
        same_name = [item for item in created if item.original_name.casefold() == row.original_name.casefold()]
        if len({item.base_price for item in same_name}) > 1:
            row.conflict_flag = True
            row.save(update_fields=["conflict_flag"])
    evidence.fact_key = "menu_items"
    evidence.fact_value = [{"name": row.original_name, "description": row.description, "price": str(row.base_price) if row.base_price is not None else None, "currency": row.currency} for row in created]
    evidence.save(update_fields=["fact_key", "fact_value"])
    return menu, created


def discover_and_ingest_menus(restaurant, *, job=None):
    from apps.competitive_analysis.models import DataCoverage
    from apps.integrations.services.website_research import RestaurantWebsiteResearch

    now = timezone.now()
    coverage = DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="menu", defaults={
        "attempted": True, "source_discovered": bool(restaurant.website), "content_accessible": False,
        "extraction_succeeded": False, "missing_fields": ["menu_sources"],
        "limitation": "No official website URL is available." if not restaurant.website else "",
        "freshness_at": now,
    })[0]
    if not restaurant.website:
        return []
    try:
        pages = RestaurantWebsiteResearch().collect_menu_pages(restaurant.website, research_job_id=job.pk if job else None)
    except Exception as exc:
        coverage.limitation = str(exc)[:500]
        coverage.save(update_fields=["limitation", "updated_at"])
        raise
    created = []
    for source_url, page_text, content_type in pages:
        if content_type == "text/html":
            menu, rows = ingest_menu(restaurant, source_text=page_text, source_url=source_url, source_type="website", sales_channel="unknown", observed_at=now)
            if menu:
                created.append(menu)
    coverage.content_accessible = bool(pages)
    coverage.extraction_succeeded = bool(created)
    coverage.required_fields_available = ["name", "price"] if created else []
    coverage.missing_fields = [] if created else ["menu_items"]
    if pages and not created:
        coverage.limitation = "Pages were accessible but no structured menu items with prices were extracted."
    coverage.freshness_at = now
    coverage.save()
    return created
