"""Page classification, selection and cleanup for crawled restaurant sites.

`prepare_pages`, `clean_markdown` and `extract_menu_image_urls` are ported from the tested
ai_workflow experiment with only typing and naming changes.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

MENU_IMAGE_PATTERN = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)", re.IGNORECASE)


def _has_keyword(value: str, keywords: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(keyword)}\b", value, re.IGNORECASE) for keyword in keywords)


def classify_page(url: str, title: str, markdown: str) -> str:
    """Rule-based page kind: home / menu / about / catering / events / other."""
    path = urlparse(url).path.strip("/").lower()
    text = f"{path} {title or ''}".lower()
    if not path:
        return "home"
    if path.endswith(".pdf") and _has_keyword(text, ("menu", "food", "drink", "lunch", "dinner", "brunch", "wine", "cocktail")):
        return "menu"
    if _has_keyword(text.replace("-", " ").replace("/", " "), ("menu", "menus", "food", "drinks", "beverages", "brunch", "lunch", "dinner", "breakfast", "happy hour", "wine", "cocktails")):
        return "menu"
    if _has_keyword(text.replace("-", " ").replace("/", " "), ("catering",)):
        return "catering"
    if _has_keyword(text.replace("-", " ").replace("/", " "), ("event", "events", "private", "parties", "groups", "calendar")):
        return "events"
    if _has_keyword(text.replace("-", " ").replace("/", " "), ("about", "story", "history", "our team", "who we are")):
        return "about"
    prices = len(re.findall(r"\$\s?\d", (markdown or "")[:6000]))
    return "menu" if prices >= 5 else "other"


def pages_block(pages: list[dict]) -> str:
    if not pages:
        return "[No captured website pages were available.]"
    blocks = []
    for page in pages:
        blocks.append(
            "\n--- PAGE ---\n"
            + f"URL: {page.get('url', '')}\nTITLE: {page.get('title', '')}\n"
            + (f"MENU_IMAGES_ATTACHED: {len(page.get('image_urls', []))}\n" if page.get("image_urls") else "")
            + (page.get("markdown") or "")
        )
    return "".join(blocks)


def prepare_pages(pages: list[dict], *, purpose: str) -> list[dict]:
    """Select pages by purpose and remove scaffolding without imposing a content budget."""
    keyword_groups = {
        "menu": ("menu", "food", "drink", "beverage", "bar", "dinner", "lunch", "brunch", "breakfast", "kids", "catering"),
        "business": ("about", "story", "history", "catering", "event", "private", "reservation", "contact", "location", "home"),
    }
    keywords = keyword_groups.get(purpose, ())
    ranked = []
    for index, page in enumerate(pages):
        content_hint = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", page.get("markdown", "") or "")[:4000]
        url_title = f"{page.get('url', '')} {page.get('title', '')}".lower()
        score = sum(3 if _has_keyword(url_title, (keyword,)) else 0 for keyword in keywords)
        if purpose == "menu":
            # Titles carry the restaurant's name ("Iron Mountain Bar & Grill"), so they match "bar" on every page.
            # Score the URL path only, and send a page only when it looks like a menu.
            score = sum(3 if _has_keyword(urlparse(page.get("url", "")).path.lower(), (keyword,)) else 0 for keyword in keywords)
            category_hits = re.findall(r"\b(appetizers?|entrees?|mains?|desserts?|sandwiches|burgers|soups?|salads?|sides?|specialties)\b", content_hint, re.IGNORECASE)
            price_count = len(re.findall(r"\$\s?\d", content_hint))
            is_event_page = _has_keyword(url_title, ("event", "events", "music", "calendar", "private")) or "privateevents" in url_title
            menu_evidence = not is_event_page and (price_count >= 2 or ("menu" in content_hint.lower() and category_hits) or len(set(category_hits)) >= 2)
            image_evidence = bool(extract_menu_image_urls([page], strict=True))
            score += 2 if menu_evidence else 0
            score += 2 if image_evidence else 0
            path_says_menu = _has_keyword(urlparse(page.get("url", "")).path.lower(), ("menu", "menus"))
            if not (menu_evidence or image_evidence or path_says_menu):
                score = 0
        ranked.append((score, index, page))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    selected = [item for item in ranked if item[0] > 0]
    if not selected:
        if purpose == "menu":
            return []
        selected = ranked
    if purpose == "business":
        home_pages = [
            item for item in ranked
            if re.sub(r"https?://[^/]+/?", "", item[2].get("url", "")).strip("/") == ""
            or _has_keyword(item[2].get("title", ""), ("home",))
        ]
        selected = home_pages + [item for item in selected if item not in home_pages]

    result = []
    for _, _, page in selected:
        image_urls = extract_menu_image_urls([page], strict=True) if purpose == "menu" else []
        cleaned = clean_markdown(page.get("markdown", ""), purpose=purpose, allowed_image_urls=image_urls)
        if not cleaned:
            continue
        result.append({"url": page.get("url", ""), "title": page.get("title", ""), "markdown": cleaned, "image_urls": image_urls})
    return result


def clean_markdown(text: str, *, purpose: str = "business", allowed_image_urls: list[str] | None = None) -> str:
    """Remove site chrome while preserving evidence needed by the selected extraction."""
    value = text or ""
    value = re.sub(r"<!--.*?-->", " ", value, flags=re.DOTALL)
    value = re.sub(r"<(script|style|noscript|svg|iframe)[^>]*>.*?</\1>", " ", value, flags=re.IGNORECASE | re.DOTALL)
    value = re.sub(r"```(?:javascript|js|css|html|json|typescript|ts)?\s*.*?```", " ", value, flags=re.IGNORECASE | re.DOTALL)
    value = re.sub(r"data:image/[^\s)]+", " ", value, flags=re.IGNORECASE)
    lines = []
    seen: set[str] = set()
    stop_markers = ("privacy policy", "do not share my information", "terms and conditions", "notice and take down", "share by:")
    nav_labels = {"home", "about", "about us", "contact", "contact us", "reservations", "reserve", "order online", "directions", "gallery", "events", "careers", "jobs"}
    for raw_line in value.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        lower = line.lower()
        if not line:
            continue
        if any(marker in lower for marker in stop_markers):
            break
        if line.startswith("```") or line.endswith("```") or lower in {"javascript", "js", "typescript", "ts", "css", "html", "json"}:
            continue
        if any(token in lower for token in ("sourceMappingURL", "webpack", "function(", "window.", "document.", "javascript:", "__next_data__")):
            continue
        image_match = MENU_IMAGE_PATTERN.fullmatch(line)
        if image_match:
            if purpose == "menu" and (allowed_image_urls is None or image_match.group(2) in allowed_image_urls):
                lines.append("[MENU_IMAGE]")
            continue
        if purpose != "menu":
            line = re.sub(r"!?\[[^\]]*\]\(https?://[^)]+\)", "", line).strip()
        else:
            allowed = set(allowed_image_urls) if allowed_image_urls is not None else None
            line = MENU_IMAGE_PATTERN.sub(
                lambda match: "[MENU_IMAGE]" if allowed is None or match.group(2) in allowed else "",
                line,
            )
            line = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", line)
        line = re.sub(r"<[^>]+>", "", line).strip()
        if not line or line in {"* * *", "---", "⋮"} or lower in nav_labels:
            continue
        if re.fullmatch(r"(?:\+?1[ -]?)?\(?\d{3}\)?[ -]?\d{3}[ -]?\d{4}", line):
            continue
        if line != "[MENU_IMAGE]" and line in seen:
            continue
        seen.add(line)
        lines.append(line)
    return "\n".join(lines)


def extract_menu_image_urls(pages: list[dict], *, strict: bool = False) -> list[str]:
    """Find likely menu images in captured Markdown without sending logos and site chrome."""
    skip_words = (
        "logo", "payment", "mapbox", "icon", "facebook", "twitter", "instagram", "pinterest",
        "cashapp", "apple pay", "google pay", "visa", "mastercard", "american express", "discover", "jcb",
    )
    menu_words = ("menu", "menus", "food", "drink", "beverage", "lunch", "dinner", "breakfast", "brunch", "kids")
    image_hint_words = ("menu", "lunch", "dinner", "breakfast", "brunch", "kids")
    urls: list[str] = []
    seen: set[str] = set()
    for page in pages:
        for url in page.get("image_urls", []) or []:
            parsed = urlparse(url)
            page_url = str(page.get("url", "")).rstrip("/")
            if url.rstrip("/") == page_url or parsed.netloc.endswith("maps.googleapis.com") or parsed.path.lower().endswith(".svg"):
                continue
            if url not in seen:
                seen.add(url)
                urls.append(url)
        page_text = f"{page.get('url', '')} {page.get('title', '')}".lower()
        page_is_menu = _has_keyword(page_text, menu_words)
        markdown = page.get("markdown", "") or ""
        readable_text = MENU_IMAGE_PATTERN.sub(" ", markdown)
        image_only_menu = page_is_menu and _has_keyword(page_text, ("menu", "menus")) and not re.search(r"\$\s?\d|\b(appetizers?|entrees?|mains?|desserts?|lunch|dinner|drinks?|beverages?)\b", readable_text, re.IGNORECASE)
        has_menu_document = bool(re.search(r"\]\(https?://[^)]*(?:\.pdf|/file/)[^)]*\)", markdown, re.IGNORECASE))
        for alt, url in MENU_IMAGE_PATTERN.findall(page.get("markdown", "") or ""):
            alt_text = alt.lower()
            parsed = urlparse(url)
            page_url = str(page.get("url", "")).rstrip("/")
            if url.rstrip("/") == page_url or parsed.netloc.endswith("maps.googleapis.com") or parsed.path.lower().endswith(".svg"):
                continue
            if any(word in alt_text for word in skip_words):
                continue
            image_text = f"{alt_text} {url.lower()}"
            image_has_menu_hint = _has_keyword(image_text, image_hint_words if strict else menu_words)
            if not page_is_menu and not image_has_menu_hint:
                continue
            if image_only_menu and has_menu_document and not image_has_menu_hint:
                continue
            if page_is_menu and not image_only_menu and not image_has_menu_hint:
                continue
            if url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


