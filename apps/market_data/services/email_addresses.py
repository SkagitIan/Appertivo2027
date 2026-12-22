"""Extract and persist public email addresses found in crawled website pages."""
import html
import re
from urllib.parse import unquote

from apps.market_data.models import WebsiteEmail, WebPage


EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
JUNK_DOMAINS = ("sentry", "wixpress", "squarespace", "godaddy", "wordpress", "yourdomain", "cloudflare")
PLACEHOLDER_DOMAINS = {"example.com", "example.org", "domain.com", "email.com", "yourdomain.com", "mysite.com"}


def _address(value):
    value = unquote(html.unescape(str(value or ""))).strip()
    if value.lower().startswith("mailto:"):
        value = value[7:].split("?", 1)[0]
    return value.lower().rstrip(".,;:)]}")


def _usable(address):
    domain = address.rsplit("@", 1)[-1]
    return domain not in PLACEHOLDER_DOMAINS and not any(marker in domain for marker in JUNK_DOMAINS)


def _link_value(link):
    if isinstance(link, str):
        return link
    if isinstance(link, dict):
        return link.get("url") or link.get("href") or ""
    return ""


def extract_page_emails(page, *, raw_links=None):
    """Return unique ``(address, source_kind)`` pairs from one stored page."""
    found = set()
    for address in EMAIL.findall(html.unescape(page.markdown or "")):
        cleaned = _address(address)
        if cleaned:
            found.add((cleaned, "page_text"))
    for link in raw_links if raw_links is not None else (page.links or []):
        value = _link_value(link)
        if str(value).lower().startswith("mailto:"):
            for address in EMAIL.findall(_address(value)):
                cleaned = _address(address)
                if cleaned:
                    found.add((cleaned, "mailto"))
    return sorted(found)


def index_page_emails(page, *, raw_links=None):
    """Upsert all addresses from a page and return the saved rows."""
    saved = []
    for address, source_kind in extract_page_emails(page, raw_links=raw_links):
        row, _ = WebsiteEmail.objects.update_or_create(
            venue=page.venue,
            address=address,
            source_url=page.url,
            source_kind=source_kind,
            defaults={"page": page, "usable": _usable(address)},
        )
        saved.append(row)
    return saved


def index_venue_emails(venue):
    """Backfill or refresh the email index from every stored page for a venue."""
    saved = []
    for page in WebPage.objects.filter(venue=venue).order_by("-fetched_at", "-pk"):
        saved.extend(index_page_emails(page))
    return saved
