"""Owner menu upload: when no solid menu could be read from the website, the owner can give us a PDF, photos or pasted text.

Files are checked by signature (not the file name), stored briefly in the database, and read by a background job
(`market_data.process_menu_upload`): PDF text is read directly; scanned PDFs are rendered to page images; images go to the
vision model through AIGateway. The result is an ExtractedMenu with origin "owner", which analysis prefers over website menus.
Spend is bounded: files, size, PDF pages, images, and submit rounds per run are all capped, and an identical upload is never re-read.
"""
import hashlib
import io
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.market_data.models import ExtractedMenu, MenuUpload
from apps.market_data.services import menus

logger = logging.getLogger(__name__)
TEXT_TYPES = (".txt", ".md", ".csv")
LIMITS = {"MAX_FILES": 8, "MAX_BYTES": 10 * 1024 * 1024, "MAX_PDF_PAGES": 8, "MAX_BATCHES_PER_RUN": 3, "MIN_ITEMS": 12, "MAX_TEXT_CHARS": 60000}


def limit(name):
    return settings.MARKET_DATA.get("MENU_UPLOAD_" + name, LIMITS[name])


def menu_is_weak(venue):
    """True when we have no solid menu for this venue: nothing usable, or fewer than MIN_ITEMS items. A partial read with enough items is fine."""
    menu = ExtractedMenu.current_for(venue, usable_only=True)
    if menu is None:
        return True
    return menu.items.count() < limit("MIN_ITEMS")


def sniff(name, data):
    """('pdf'|'image'|'text'|'', content_type) from the file's own bytes."""
    if data.startswith(b"%PDF"):
        return "pdf", "application/pdf"
    image = menus.sniff_image(data)
    if image:
        return "image", image
    if name.lower().endswith(TEXT_TYPES):
        try:
            data.decode("utf-8")
            return "text", "text/plain"
        except UnicodeDecodeError:
            return "", ""
    return "", ""


class UploadProblem(ValueError):
    """A reason the owner can read."""


def save_uploads(run, files, pasted_text=""):
    """Validate and store the submitted files (and pasted text). Returns the saved MenuUpload rows or raises UploadProblem."""
    files = [f for f in files if f]
    if not files and not pasted_text.strip():
        raise UploadProblem("Choose a file or paste your menu text.")
    if len(files) > limit("MAX_FILES"):
        raise UploadProblem(f"Please send at most {limit('MAX_FILES')} files at a time.")
    batch = (run.menu_uploads.order_by("-batch").values_list("batch", flat=True).first() or 0) + 1
    if batch > limit("MAX_BATCHES_PER_RUN"):
        raise UploadProblem("You've already sent your menu a few times for this report. Choose \"Continue without it\" or contact us.")
    prepared = []
    for f in files:
        if f.size > limit("MAX_BYTES"):
            raise UploadProblem(f"{f.name} is larger than {limit('MAX_BYTES') // (1024 * 1024)} MB.")
        data = f.read()
        kind, content_type = sniff(f.name, data)
        if not kind:
            raise UploadProblem(f"{f.name} isn't a PDF, photo (JPEG, PNG, WebP) or text file. For a Word or Google doc, save it as a PDF first.")
        prepared.append((f.name[:200], kind, content_type, data))
    text = pasted_text.strip()
    if text:
        prepared.append(("Pasted menu text", "text", "text/plain", text[:limit("MAX_TEXT_CHARS")].encode("utf-8")))
    return [MenuUpload.objects.create(run=run, venue=run.subject, original_name=name, kind=kind, content_type=ctype, byte_size=len(data),
                                      sha256=hashlib.sha256(data).hexdigest(), data=data, batch=batch) for name, kind, ctype, data in prepared]


def _pdf_pages(data, label, image_slots):
    """Choose text or a bounded render independently for each page of a mixed PDF."""
    import re
    import pypdfium2

    doc = pypdfium2.PdfDocument(data)
    pages, images, problems = [], [], []
    try:
        if len(doc) > limit("MAX_PDF_PAGES"):
            problems.append(f"{label}: pages beyond the PDF limit were skipped.")
        for index in range(min(len(doc), limit("MAX_PDF_PAGES"))):
            source = f"{label} page {index + 1}"
            page = doc[index]
            try:
                text_page = page.get_textpage()
                try:
                    text = text_page.get_text_range().strip()
                finally:
                    text_page.close()
                # Broken letter spacing and columns with detached prices need the visual layout.
                aligned = len(re.findall(r"[A-Za-z]{3,}.*?\d+\s*\.?\s*$", text, re.M))
                visual = len(text) < 200 or aligned < 3 or re.search(r"(?:\b[A-Za-z] ){4}", text)
                if visual and len(images) < image_slots:
                    buffer = io.BytesIO()
                    scale = min(3, 2050 / max(page.get_size()))
                    page.render(scale=scale).to_pil().convert("RGB").save(buffer, format="PNG")
                    images.append((source, "image/png", buffer.getvalue()))
                elif text:
                    pages.append({"url": source, "title": source, "markdown": text[:limit("MAX_TEXT_CHARS")]})
                    if visual:
                        problems.append(f"{source}: image limit reached, used text only.")
                else:
                    problems.append(f"{source}: image limit reached, page skipped.")
            except Exception as exc:
                problems.append(f"{source}: unreadable page ({type(exc).__name__}).")
            finally:
                page.close()
    finally:
        doc.close()
    return pages, images, problems


def _gather(uploads):
    """(text pages, images as (label, content_type, bytes), per-file problems)."""
    pages, images, problems = [], [], []
    for upload in uploads:
        data = bytes(upload.data)
        try:
            if upload.kind == "text":
                pages.append({"url": f"upload:{upload.original_name}", "title": upload.original_name, "markdown": data.decode("utf-8")[:limit("MAX_TEXT_CHARS")]})
            elif upload.kind == "image":
                if len(images) < settings.MARKET_DATA["MENU_MAX_IMAGES"]:
                    images.append((f"upload:{upload.original_name}", upload.content_type, data))
                else:
                    problems.append(f"{upload.original_name}: image limit reached.")
            else:
                pdf_pages, renders, warnings = _pdf_pages(data, f"upload:{upload.original_name}", settings.MARKET_DATA["MENU_MAX_IMAGES"] - len(images))
                pages.extend(pdf_pages)
                images.extend(renders)
                problems.extend(warnings)
        except Exception as exc:  # a damaged file is reported on that file; the others still count
            logger.warning("Menu upload %s could not be read: %s", upload.pk, type(exc).__name__)
            upload.status, upload.error = MenuUpload.Status.FAILED, "This file could not be opened."
            upload.save(update_fields=["status", "error"])
            problems.append(f"{upload.original_name}: unreadable file.")
    return pages, images[:settings.MARKET_DATA["MENU_MAX_IMAGES"]], problems


def process_uploads(run, *, gateway=None):
    """Read every pending upload for the run into one owner ExtractedMenu. Returns the menu or None. Paid AI calls: one for text, one per image batch."""
    uploads = list(run.menu_uploads.filter(status=MenuUpload.Status.PENDING))
    if not uploads:
        return None
    venue = run.subject
    pages, images, problems = _gather(uploads)
    ok = [u for u in uploads if u.status == MenuUpload.Status.PENDING]
    if not pages and not images:
        _finish(ok, "No readable pages. Try a clearer photo or PDF.", failed=True)
        return None
    digest = hashlib.sha256(json.dumps({"owner": True, "warnings": problems, "pages": [p["markdown"] for p in pages], "images": sorted(hashlib.sha256(d).hexdigest() for _, _, d in images)}, sort_keys=True).encode()).hexdigest()
    existing = venue.menus.filter(input_hash=digest, origin="owner").exclude(status=ExtractedMenu.Status.FAILED).first()
    if existing:
        _finish(ok, "")
        return existing
    gateway = gateway or AIGateway()
    results, notes, failures, request_ids = [], [f"Read from {len(uploads)} file(s) uploaded by the owner."], 0, []
    notes.extend(problems)
    failures += len(problems)
    if pages:
        try:
            result = menus._call(gateway, menus.text_prompt(venue.name, pages), run)
            results.append(("text", result))
            request_ids.append(result["request_id"])
        except Exception as exc:
            notes.append(f"Text extraction failed: {type(exc).__name__}")
            failures += 1
    per_call = max(1, settings.MARKET_DATA["MENU_IMAGES_PER_CALL"])
    for start in range(0, len(images), per_call):
        batch = images[start:start + per_call]
        try:
            result = menus._call(gateway, menus.image_prompt(venue.name, [label for label, _, _ in batch]), run, images=[(ctype, data) for _, ctype, data in batch])
            results.append(("image", result))
            request_ids.append(result["request_id"])
        except Exception as exc:
            notes.append(f"Image batch {start // per_call + 1} failed: {type(exc).__name__}")
            failures += 1
    menu, status, items = menus.build_menu(venue, digest, results, failures, notes, request_ids, [p["url"] for p in pages], [label for label, _, _ in images], origin="owner")
    if status == ExtractedMenu.Status.FAILED or not items:
        _finish(ok, "We couldn't read any menu items from this. Try a clearer photo or a PDF.", failed=True)
        return None
    _finish(ok, "")
    return menu


def _finish(uploads, error, *, failed=False):
    for upload in uploads:
        upload.status = MenuUpload.Status.FAILED if failed else MenuUpload.Status.PROCESSED
        upload.error = error[:300]
        upload.data = b""  # the file itself is not kept once read
        upload.processed_at = timezone.now()
        upload.save(update_fields=["status", "error", "data", "processed_at"])


def purge_old(days=30):
    """Housekeeping: clear any file bytes still held after `days` (for example uploads that never got processed)."""
    return MenuUpload.objects.filter(created_at__lt=timezone.now() - timedelta(days=days)).exclude(data=b"").update(data=b"")
