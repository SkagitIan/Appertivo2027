"""Menu extraction lane: crawled pages and menu images into MenuItem rows.

Text and images go in separate calls. Images are downloaded here, checked by file signature
and size, and sent inline, so one bad image is skipped instead of failing the whole menu.
"""
import hashlib
import ipaddress
import json
import re
import socket
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.db import transaction

from apps.ai_engine.models import AIRequest
from apps.ai_engine.services.gateway import AIGateway, AIProviderUnavailable
from apps.integrations.services.provider_errors import error_from_exception
from apps.market_data.models import AcquisitionTask, CrawlSnapshot, ExtractedMenu, MenuAsset, MenuItem, WebPage
from apps.market_data.services.menu_documents import menu_documents
from apps.market_data.services.menu_tags import needs_tags, tag_menu
from apps.market_data.services.outcomes import CostTally, Done, StopTask
from apps.market_data.services.pages import extract_menu_image_urls, pages_block, prepare_pages
from apps.market_data.services.prices import normalized_price_options

PROMPT_VERSION = 4  # 4: preserve labelled options and rebuild after non-null write hardening
Status = AcquisitionTask.Status

ITEM_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "category", "description", "price_text", "price_min", "price_max", "price_options", "variants", "included_items", "ingredients_explicit", "source_url"],
    "properties": {
        "name": {"type": "string"},
        "category": {"type": "string"},
        "description": {"type": ["string", "null"]},
        "price_text": {"type": ["string", "null"]},
        "price_min": {"type": ["number", "null"]},
        "price_max": {"type": ["number", "null"]},
        "price_options": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["label", "price"], "properties": {
            "label": {"type": "string"}, "price": {"type": ["number", "null"]},
        }}},
        "variants": {"type": "array", "items": {"type": "string"}},
        "included_items": {"type": "array", "items": {"type": "string"}},
        "ingredients_explicit": {"type": "array", "items": {"type": "string"}},
        "source_url": {"type": "string"},
    },
}
MENU_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["status", "items", "coverage_notes"],
    "properties": {
        "status": {"type": "string", "enum": ["complete", "partial", "not_found"]},
        "items": {"type": "array", "items": ITEM_SCHEMA},
        "coverage_notes": {"type": "array", "items": {"type": "string"}},
    },
}

RULES = """Extract every distinct food, drink, side, add-on, kids, catering and variant item. Copy category, description, included sides, the displayed price exactly as written (price_text) and ingredients the menu lists; leave a field empty rather than guess. Fill price_min/price_max only from a displayed price. When a line shows multiple explicitly labelled prices, preserve each as price_options with a short label such as full, half, kids, side or add-on. Never turn an unlabeled amount into a portion label, and never use an add-on or smaller portion as the base price. Give the source URL for each item. Use status "complete" when the menu appears fully captured, "partial" when parts are missing or unreadable, "not_found" with zero items when there is no usable menu, and explain gaps in coverage_notes."""


def _setting(name):
    return settings.MARKET_DATA[name]


def text_prompt(venue_name, pages):
    return f"""Extract the published menu for this restaurant into the requested JSON. Use only the supplied pages.

RESTAURANT: {venue_name}

CAPTURED WEBSITE PAGES
{pages_block(pages)}

{RULES}"""


def image_prompt(venue_name, image_urls):
    listing = "\n".join(f"Image {index}: {url}" for index, url in enumerate(image_urls, start=1))
    return f"""Extract the menu items visible in the attached images for this restaurant into the requested JSON. Use only what is readable in the images. Read each column separately and pair each dish with its aligned price. A trailing period such as 28. can indicate a whole dollar price. Images that are not menus (food photos, logos, signs) contribute no items.

RESTAURANT: {venue_name}

ATTACHED IMAGES (in order; use the matching URL as source_url)
{listing}

{RULES}"""


# ----- images -----

SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def sniff_image(data):
    for signature, content_type in SIGNATURES:
        if data.startswith(signature):
            return content_type
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _public_host(url):
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443)}
    except socket.gaierror:
        return False
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def download_image(url, *, max_bytes, timeout, http=requests):
    """Return (content_type, data, status, error). Never raises for a bad image."""
    if not _public_host(url):
        return "", b"", MenuAsset.Status.DOWNLOAD_FAILED, "Not a public http(s) address."
    try:
        with http.get(url, timeout=timeout, stream=True, headers={"User-Agent": "AppertivoMenuFetcher/1.0"}) as response:
            if response.status_code >= 400:
                return "", b"", MenuAsset.Status.DOWNLOAD_FAILED, f"HTTP {response.status_code}"
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > max_bytes:
                    return "", b"", MenuAsset.Status.TOO_LARGE, f"Larger than {max_bytes} bytes."
                chunks.append(chunk)
    except requests.RequestException as exc:
        return "", b"", MenuAsset.Status.DOWNLOAD_FAILED, str(exc)[:300]
    data = b"".join(chunks)
    content_type = sniff_image(data)
    if not content_type:
        return "", data, MenuAsset.Status.INVALID, "File is not a JPEG, PNG, GIF or WebP image."
    return content_type, data, MenuAsset.Status.OK, ""


def collect_images(venue, image_urls, page_by_url, *, http=requests):
    """Download candidate menu images and record each as a MenuAsset. Returns usable (url, type, bytes)."""
    usable = []
    for url in image_urls[: _setting("MENU_MAX_IMAGES")]:
        content_type, data, status, error = download_image(url, max_bytes=_setting("MENU_IMAGE_MAX_BYTES"), timeout=_setting("MENU_IMAGE_TIMEOUT"), http=http)
        MenuAsset.objects.update_or_create(
            venue=venue, url_hash=hashlib.sha256(url.encode()).hexdigest(),
            defaults={
                "page": page_by_url.get(url), "source_url": url[:1000], "status": status, "error": error,
                "content_type": content_type, "byte_size": len(data) or None,
                "sha256": hashlib.sha256(data).hexdigest() if data else "",
            },
        )
        if status == MenuAsset.Status.OK:
            usable.append((url, content_type, data))
    return usable


# ----- extraction -----

def _price(value):
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError):
        return None
    return amount if Decimal("0") <= amount < Decimal("100000") else None


def _strings(values, limit=200):
    return [str(value)[:limit] for value in (values or []) if isinstance(value, (str, int, float))][:50]


def _item_key(item):
    name = re.sub(r"[^\w]+", " ", str(item.get("name") or "").lower()).strip()
    price = re.sub(r"\s+", "", str(item.get("price_text") or "").lower())
    return name, price


def input_hash(pages, images):
    model = settings.AI_PROVIDER_SETTINGS.get("openai", {}).get("default_model", "")
    material = {
        "prompt_version": PROMPT_VERSION, "model": model,
        "pages": sorted(page["content_hash"] for page in pages),
        "images": sorted(hashlib.sha256(data).hexdigest() for _, _, data in images),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def _call(gateway, prompt, run, *, images=None):
    return gateway.generate(
        prompt, task_category="structured", response_schema=MENU_SCHEMA, max_output_tokens=_setting("MENU_MAX_OUTPUT_TOKENS"),
        images=images, timeout=_setting("MENU_AI_TIMEOUT"), organization=run.organization, restaurant=run.restaurant, user=run.initiated_by,
    )


def _raise_if_stop_or_retry(exc):
    """Account and transient problems go back to the runner; a rejected input is only a note."""
    if isinstance(exc, AIProviderUnavailable):
        raise exc
    error = error_from_exception("openai", exc, "menu extraction")
    if error.blocking or error.retryable:
        raise error from exc
    return str(error)


def build_menu(venue, digest, results, failures, notes, request_ids, pages_used, images_used, *, origin="website"):
    """Turn extraction results [(source_kind, result)] into one saved ExtractedMenu with its items. Returns (menu, status, items)."""
    items, seen, statuses, model, provider = [], set(), [], "", ""
    for source_kind, result in results:
        payload = result.get("structured_output") or {}
        if not isinstance(payload, dict):
            notes.append(f"{source_kind.title()} extraction returned unreadable output.")
            failures += 1
            continue
        model, provider = result.get("model", model), result.get("provider", provider)
        statuses.append(payload.get("status"))
        notes.extend(_strings(payload.get("coverage_notes"), 500))
        for item in payload.get("items") or []:
            if not isinstance(item, dict) or not str(item.get("name") or "").strip():
                continue
            key = _item_key(item)
            if key in seen:
                continue
            seen.add(key)
            items.append((source_kind, item))

    if not items:
        status = ExtractedMenu.Status.FAILED if failures and not results else ExtractedMenu.Status.NOT_FOUND
    elif failures or any(value != "complete" for value in statuses):
        status = ExtractedMenu.Status.PARTIAL
    else:
        status = ExtractedMenu.Status.COMPLETE
    # Serialize only the final write. Two workers can ask for the same shared menu at
    # once; the second writer reuses the first result instead of creating another menu
    # or another set of items. (The model call itself remains outside the transaction.)
    with transaction.atomic():
        type(venue).objects.select_for_update().get(pk=venue.pk)
        existing = ExtractedMenu.objects.select_for_update().filter(
            venue=venue, input_hash=digest, origin=origin,
        ).exclude(status=ExtractedMenu.Status.FAILED).first()
        if existing:
            return existing, existing.status, list(existing.items.values("name"))
        menu = ExtractedMenu.objects.create(
            venue=venue, input_hash=digest, provider=provider, model=model, prompt_version=PROMPT_VERSION, status=status,
            pages_used=pages_used, images_used=images_used, origin=origin,
            coverage_notes=notes[:50], ai_requests=request_ids,
        )
        MenuItem.objects.bulk_create([
            MenuItem(
                menu=menu, name=str(item["name"])[:300], category=str(item.get("category") or "")[:200],
                description=str(item.get("description") or ""), price_text=str(item.get("price_text") or "")[:120],
                price_min=_price(item.get("price_min")), price_max=_price(item.get("price_max")),
                # Keep the JSON column non-null even when a model returns null or
                # omits the optional structured options field.
                price_options=normalized_price_options(item.get("price_options")) or [],
                variants=_strings(item.get("variants")), included_items=_strings(item.get("included_items")),
                ingredients_explicit=_strings(item.get("ingredients_explicit")), ingredients_inferred=_strings(item.get("ingredients_inferred")),
                source_kind=source_kind, source_url=str(item.get("source_url") or "")[:1000], evidence_excerpt=str(item.get("evidence_excerpt") or "")[:2000],
            ) for source_kind, item in items
        ])
    return menu, status, items


def run_menu(task, *, http=requests):
    from .published_prices import recover
    venue, run = task.venue, task.run
    snapshot = venue.crawls.filter(status=CrawlSnapshot.Status.COMPLETED).first()
    if snapshot is None:
        return Done(Status.SKIPPED, "No completed crawl to read menus from.")
    stored = list(WebPage.objects.filter(venue=venue, snapshot=snapshot))
    by_url = {page.url: page for page in stored}
    candidates = prepare_pages([{"url": p.url, "title": p.title, "markdown": p.markdown} for p in stored], purpose="menu")
    image_urls = extract_menu_image_urls(candidates)
    documents = menu_documents(venue.website, stored)
    rendered = {url.split("#")[0] for url, _, _ in documents}
    candidates = [page for page in candidates if page["url"] not in rendered]
    slots = max(0, _setting("MENU_MAX_IMAGES") - len(documents))
    images = documents + collect_images(venue, image_urls[:slots], by_url, http=http)
    text_pages = [{"url": page["url"], "title": page["title"], "markdown": page["markdown"].replace("[MENU_IMAGE]", "").strip()} for page in candidates]
    text_pages = [page for page in text_pages if page["markdown"]]
    used_pages = [{"url": page["url"], "content_hash": by_url[page["url"]].content_hash} for page in text_pages if page["url"] in by_url]
    digest = input_hash(used_pages, images)
    # A force-refresh re-crawls the website, but identical page/image inputs must still
    # reuse the existing extraction. Re-running the model for the same digest creates
    # duplicate menus and spends money without adding information.
    existing = venue.menus.filter(input_hash=digest).exclude(status=ExtractedMenu.Status.FAILED).first()
    if existing:
        recover(existing, text_pages)
        tagged = _tag(existing, task, run)
        return Done(Status.CACHED, f"Menu unchanged since {existing.extracted_at:%b %d} ({existing.items.count()} items).{tagged}")
    if not text_pages and not images:
        ExtractedMenu.objects.create(venue=venue, input_hash=digest, prompt_version=PROMPT_VERSION, status=ExtractedMenu.Status.NOT_FOUND, coverage_notes=["No menu pages or menu images were found on the crawled site."])
        return Done(Status.SUCCEEDED, "No menu found on the website.")

    gateway = AIGateway()
    results, notes, failures, request_ids = [], [], 0, []
    if text_pages:
        try:
            result = _call(gateway, text_prompt(venue.name, text_pages), run)
            results.append(("text", result))
            request_ids.append(result["request_id"])
        except Exception as exc:
            notes.append(f"Text extraction failed: {_raise_if_stop_or_retry(exc)[:300]}")
            failures += 1
    per_call = max(1, _setting("MENU_IMAGES_PER_CALL"))
    for start in range(0, len(images), per_call):
        batch = images[start:start + per_call]
        try:
            result = _call(gateway, image_prompt(venue.name, [url for url, _, _ in batch]), run, images=[(ctype, data) for _, ctype, data in batch])
            results.append(("image", result))
            request_ids.append(result["request_id"])
        except Exception as exc:
            notes.append(f"Image batch {start // per_call + 1} skipped: {_raise_if_stop_or_retry(exc)[:300]}")
            failures += 1

    tally = CostTally()
    for record in AIRequest.objects.filter(request_id__in=request_ids):
        tally.add(record.estimated_cost_usd)
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])

    menu, status, items = build_menu(venue, digest, results, failures, notes, request_ids, [page["url"] for page in used_pages], [url for url, _, _ in images])
    recover(menu, text_pages)
    if status == ExtractedMenu.Status.FAILED:
        raise StopTask("Every menu extraction call failed; see the menu's coverage notes.")
    tagged = _tag(menu, task, run)
    return Done(Status.SUCCEEDED, f"{len(items)} items ({menu.get_status_display().lower()}) from {len(used_pages)} pages and {len(images)} images.{tagged}")


TAGGING_STOPPED = "Tagging stopped (account or billing problem):"


def _tag(menu, task, run):
    """Tag the menu's dishes when not done yet. Best effort: a failure leaves it untagged for the next run."""
    if run.kind == run.Kind.PRICE:  # a price check compares prices; trend tags are not needed. Match dishes to ingredients here (free code), spread across workers
        from apps.menu_analysis.api import ensure_matched

        ensure_matched([menu.venue])
        return ""
    if not needs_tags(menu):
        return ""
    if run.tasks.filter(kind=AcquisitionTask.Kind.MENU, detail__contains=TAGGING_STOPPED).exists():
        return f" {TAGGING_STOPPED} earlier in this run."  # an account problem: don't repeat a call that can't succeed
    try:
        count, request_id = tag_menu(menu, run)
    except Exception as exc:
        error = error_from_exception("ai", exc, "menu tagging")
        if error.blocking:
            return f" {TAGGING_STOPPED} {str(exc)[:120]}"
        return f" Tagging skipped: {str(exc)[:120]}"
    tally = CostTally()  # apply() adds to the task's extraction cost
    record = AIRequest.objects.filter(request_id=request_id).first()
    tally.add(record.estimated_cost_usd if record else None)
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    return f" Tagged {count} dishes."
