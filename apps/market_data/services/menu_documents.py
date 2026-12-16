"""Read menu PDFs visually so prices stay next to the right item."""
import io
import logging
import re
import time
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

from django.conf import settings

from .freecrawl import _Fetcher, _same_site
from .pages import classify_page

logger = logging.getLogger(__name__)


def _links(pages, host):
    links = {}
    for page in pages:
        is_menu = classify_page(page.url, page.title, page.markdown) == "menu"
        if is_menu or urlparse(page.url).path.rstrip("/") == "":
            urls = list(page.links or []) + re.findall(r"\]\(([^\s)]+\.pdf(?:\?[^)\s]*)?)", page.markdown, re.I)
            for link in urls:
                url = urldefrag(urljoin(page.url, link))[0]
                path = urlparse(url).path.lower()
                if path.endswith(".pdf") and (is_menu or re.search("menu|dinner|lunch|brunch|breakfast", path)):
                    links.setdefault(url, 0 if is_menu else 1)
        if is_menu and urlparse(page.url).path.lower().endswith(".pdf"):
            links.setdefault(page.url, 1)
    return [url for url in sorted(links, key=links.get) if _same_site(url, host)]


def _render(data, count, max_bytes):
    import pypdfium2

    images = []
    doc = pypdfium2.PdfDocument(data)
    try:
        for index in range(min(len(doc), count)):
            page = doc[index]
            try:
                scale = min(3, 2050 / max(page.get_size()))
                buffer = io.BytesIO()
                page.render(scale=scale).to_pil().convert("RGB").save(buffer, format="JPEG", quality=91)
                if buffer.tell() <= max_bytes:
                    images.append((index + 1, buffer.getvalue()))
            finally:
                page.close()
    finally:
        doc.close()
    return images


def menu_documents(website, pages):
    cfg = settings.MARKET_DATA
    site = urlparse(website or "")
    host = site.hostname or ""
    urls = _links(pages, host)
    if not urls or not host:
        return []
    fetcher = _Fetcher(time.monotonic() + cfg["FREE_CRAWL_MAX_SECONDS"])
    robots = robotparser.RobotFileParser()
    images = []
    try:
        rules = fetcher.get(f"{site.scheme}://{site.netloc}/robots.txt", host=host)
        robots.parse(rules[2].decode("utf-8", "ignore").splitlines() if rules and rules[0] == 200 else [])
        fetcher.max_bytes = cfg["MENU_IMAGE_MAX_BYTES"]
        for url in urls[:cfg["FREE_CRAWL_PAGE_LIMIT"]]:
            remaining = cfg["MENU_MAX_IMAGES"] - len(images)
            if remaining <= 0 or time.monotonic() >= fetcher.deadline:
                break
            if not robots.can_fetch(cfg["FREE_CRAWL_USER_AGENT"], url):
                continue
            try:
                result = fetcher.get(url, host=host)
                if not result or result[0] != 200 or not result[2].startswith(b"%PDF-"):
                    continue
                for number, data in _render(result[2], min(remaining, cfg["FREE_CRAWL_PDF_PAGES"]), fetcher.max_bytes):
                    images.append((f"{url}#page={number}", "image/jpeg", data))
            except Exception:
                logger.warning("Could not read a menu PDF on %s", host, exc_info=True)
    except Exception:
        logger.warning("Could not retrieve menu documents on %s", host, exc_info=True)
    finally:
        fetcher.http.close()
    return images
