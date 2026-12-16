"""Staff-only view of the stored menu and the last completed crawl."""
import re
from collections import Counter
from urllib.parse import urlparse

from apps.market_data.models import ExtractedMenu
from apps.market_data.services.menu_documents import _links
from apps.market_data.services.pages import extract_menu_image_urls, prepare_pages
from .services import base_price, excluded


def sources(venue, menu, items):
    crawl = venue.crawls.filter(status="completed").first()
    discovered = []
    if crawl:
        pages = list(crawl.pages.all())
        discovered = _links(pages, urlparse(venue.website or "").hostname or "")
        prepared = prepare_pages([{"url": p.url, "title": p.title, "markdown": p.markdown} for p in pages], purpose="menu")
        discovered.extend(extract_menu_image_urls(prepared))
    attempts = menu.pages_used + menu.images_used if menu else []
    counts = Counter(i.source_url for i in items if i.source_url)
    rendered = {url.split("#page=")[0] for url in attempts if "#page=" in url}
    urls = dict.fromkeys([u for u in discovered if u not in rendered] + attempts + list(counts))
    return [{"url": url, "link": url.startswith(("https://", "http://")),
             "attempted": url in attempts, "count": counts[url]} for url in urls]


def nearby_price(item, pages):
    """A review clue only. Never copy the next item's price into the menu."""
    text = pages.get(item.source_url, "")
    if not text or not item.name:
        return ""
    heading = re.search(r"(?im)^\s*[*# ]*" + re.escape(item.name) + r"[\\* ]*$", text)
    if not heading:
        return ""
    block = text[heading.end():heading.end() + 350].split("![", 1)[0].split("##", 1)[0]
    hit = re.search(r"(?m)^\s*(\$\d{1,5}(?:\.\d{2})?)\s*$", block)
    return hit[1] if hit else ""


def report(venue, data):
    menu = ExtractedMenu.current_for(venue, usable_only=True)
    latest = venue.menus.first()
    items = list(menu.items.order_by("category", "name", "pk")) if menu else []
    urls = {item.source_url for item in items if not item.price_min and item.source_url and not excluded(item)}
    pages = dict(venue.pages.filter(url__in=urls).order_by("fetched_at").values_list("url", "markdown"))
    warnings = []
    matching = data["matching"]
    results = {d.get("tag"): d for d in data["result"]["dishes"]}
    pending = Counter(c["owner"] for c in matching.get("choices", []) if not c["approved"])
    counts, details = Counter(), []
    for number, item in enumerate(items, 1):
        key = f"S.{number}"
        row = results.get(key, {})
        if excluded(item):
            state = "Filtered section or beverage"
        elif not item.price_min:
            state = "No numeric price"
            hint = nearby_price(item, pages)
            if hint:
                warnings.append({"item": item.name, "hint": hint})
        else:
            counts["priced"] += 1
            if row.get("status") == "compared":
                state = "Matched"
                counts["matched"] += 1
            elif matching["method"] != "model":
                state = "No automatic match"
            elif pending[key]:
                state = "Possible only"
                counts["possible"] += 1
            else:
                state = "No comparable retained"
                counts["unmatched"] += 1
        if base_price(item) != item.price_min:
            state += f" · Using base price ${base_price(item):.2f} before add-ons"
        details.append({"item": item, "state": state, "pending": pending[key], "row": row})
    return {"warnings": warnings, "menu": menu, "latest": latest if latest != menu else None, "items": details, "counts": dict(counts),
            "sources": sources(venue, menu, items), "pending": sum(pending.values()),
            "unattributed": sum(not i.source_url for i in items)}
