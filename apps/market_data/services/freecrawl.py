"""Free website fetch, tried before Firecrawl.

Many restaurant sites are plain HTML. This fetches the start page and a few same-site pages that look like menus
(plain HTTP, robots.txt respected, public hosts only, small and time-bounded), turns them into markdown, and reads menu
PDFs. It returns page records shaped like Firecrawl's, so `crawl.store_pages` and the menu step work unchanged.
`accepted` is true only when menu evidence was found; otherwise the caller falls back to Firecrawl (JavaScript sites).
No provider is called, so there is no cost.
"""
import io
import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

import requests
from django.conf import settings

from apps.market_data.services.pages import classify_page

SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "template", "iframe", "canvas"}
BLOCK_TAGS = {"p", "div", "section", "article", "header", "footer", "ul", "ol", "table", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "main", "nav"}
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".zip", ".mp4", ".mp3", ".css", ".js", ".ico", ".xml", ".doc", ".docx")
SOCIAL_HOSTS = ("facebook.com", "instagram.com", "twitter.com", "x.com", "tiktok.com", "youtube.com", "linkedin.com", "yelp.com", "tripadvisor.com")
MENU_WORDS = ("menu", "food", "drink", "lunch", "dinner", "brunch", "breakfast", "happy", "wine", "cocktail", "dessert", "order", "catering")
OTHER_WORDS = ("about", "story", "hours", "location", "visit", "events", "private")
PRICE = re.compile(r"\$\s?\d")


class _Page(HTMLParser):
    """HTML to light markdown plus the links and title."""

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.title, self.links, self.parts = base, "", [], []
        self._skip, self._in_title, self._heading = 0, False, ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if not self._skip and tag in ("iframe", "object", "embed"):
            source = a.get("src") or a.get("data") or ""
            if urlparse(source).path.lower().endswith(".pdf"):
                self.links.append(urljoin(self.base, source))
        if tag == "title":
            self._in_title = True
        if tag in SKIP_TAGS and tag != "head":
            self._skip += 1
        if self._skip:
            return
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("#" * int(tag[1]) + " ")
        elif tag == "li":
            self.parts.append("- ")
        elif tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag == "a" and a.get("href"):
            self.links.append(urljoin(self.base, a["href"]))
        elif tag == "img" and (a.get("data-src") or a.get("src")):
            a["src"] = a.get("data-src") or a["src"]
            if a["src"].startswith(("data:", "blob:")):
                return
            self.parts.append(f"\n![{(a.get('alt') or '')[:80]}]({urljoin(self.base, a['src'])})\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in SKIP_TAGS and tag != "head" and self._skip:
            self._skip -= 1
        if tag in BLOCK_TAGS and not self._skip:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)

    def markdown(self):
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(self.parts))
        return re.sub(r"\n\s*\n+", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()


def html_to_page(html, url):
    parser = _Page(url)
    parser.feed(html)
    return parser.markdown(), parser.title.strip()[:300], parser.links


SHELL_MARKERS = (r'id=["\']root["\']', r'id=["\']__next["\']', r'id=["\']app["\']', r"__NEXT_DATA__", r"window\.__NUXT__", r"ng-app", r"data-reactroot")
NEEDS_JS_NOTICE = re.compile(r"(enable|turn on) javascript|requires javascript|javascript is (disabled|required)", re.I)


def needs_javascript(html, markdown):
    """True when the raw HTML is an app shell: little visible text and either a known framework mount point, a 'please enable JavaScript'
    notice, or script bytes far larger than the readable text."""
    visible = _text_chars(markdown)
    if visible >= 600:
        return False
    scripts = sum(len(m) for m in re.findall(r"<script\b[^>]*>.*?</script>", html, re.S | re.I))
    return bool(NEEDS_JS_NOTICE.search(html)) or any(re.search(m, html, re.I) for m in SHELL_MARKERS) or scripts > 20 * max(visible, 1)


def _text_chars(markdown):
    return len(re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown))


def _public(host):
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, None)}
    except OSError:
        return False
    return bool(addresses) and all(ipaddress.ip_address(a).is_global for a in addresses)


def _same_site(url, host):
    other = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return other == host.removeprefix("www.")


class _Fetcher:
    def __init__(self, deadline, session=None):
        cfg = settings.MARKET_DATA
        self.timeout, self.max_bytes, self.deadline = cfg["FREE_CRAWL_TIMEOUT"], cfg["FREE_CRAWL_MAX_BYTES"], deadline
        self.http = session or requests.Session()
        self.http.headers.update({"User-Agent": cfg["FREE_CRAWL_USER_AGENT"], "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.5"})

    def get(self, url, *, host):
        """(status, content_type, body bytes) following up to 3 same-site redirects; None when not allowed or failed."""
        for _ in range(4):
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or parsed.port not in (None, 80, 443) or not parsed.hostname or parsed.username:
                return None
            if time.monotonic() > self.deadline or not _public(parsed.hostname):
                return None
            try:
                with self.http.get(url, timeout=self.timeout, allow_redirects=False, stream=True) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.headers.get("Location", ""))
                        if not _same_site(url, host):
                            return None
                        continue
                    body = response.raw.read(self.max_bytes + 1, decode_content=True)
                    if len(body) > self.max_bytes:
                        body = body[: self.max_bytes]
                    return response.status_code, response.headers.get("Content-Type", "").lower(), body, url
            except requests.RequestException:
                return None
        return None


def _pdf_text(body):
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(body))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages[: settings.MARKET_DATA["FREE_CRAWL_PDF_PAGES"]]).strip()
    except Exception:
        return ""


def _score(url, anchor_text=""):
    text = f"{urlparse(url).path} {anchor_text}".lower()
    if any(w in text for w in MENU_WORDS):
        return 0
    return 1 if any(w in text for w in OTHER_WORDS) else 2


def crawl(start_url, *, session=None):
    """Fetch a few pages of one site. Returns {"pages": [...], "accepted": bool, "reason": str, "fetched": int}."""
    cfg = settings.MARKET_DATA
    parsed = urlparse(start_url)
    host = (parsed.hostname or "").lower()
    if not host:
        return {"pages": [], "accepted": False, "reason": "no usable host", "fetched": 0}
    fetcher = _Fetcher(time.monotonic() + cfg["FREE_CRAWL_MAX_SECONDS"], session)
    robots = robotparser.RobotFileParser()
    robots_text = fetcher.get(f"{parsed.scheme}://{parsed.netloc}/robots.txt", host=host)
    if robots_text and robots_text[0] == 200:
        robots.parse(robots_text[2].decode("utf-8", "ignore").splitlines())
    else:
        robots.parse([])
    agent = cfg["FREE_CRAWL_USER_AGENT"]
    queue, seen, pages, limit = [(0, 0, start_url)], set(), [], cfg["FREE_CRAWL_PAGE_LIMIT"]
    while queue and len(pages) < limit:
        queue.sort(key=lambda item: (item[0], item[1]))
        score, depth, url = queue.pop(0)
        url = urldefrag(url)[0]
        if url in seen or not robots.can_fetch(agent, url):
            continue
        seen.add(url)
        got = fetcher.get(url, host=host)
        if not got:
            continue
        status, ctype, body, final = got
        if status >= 400:
            continue
        if "pdf" in ctype or final.lower().endswith(".pdf"):
            text = _pdf_text(body)
            if not text and body.startswith(b"%PDF-") and score == 0:
                text = "[Menu PDF: read page images]"
            if text:
                pages.append({"markdown": text, "metadata": {"sourceURL": final, "title": "", "statusCode": status}, "links": []})
            continue
        if "html" not in ctype and "text" not in ctype:
            continue
        markdown, title, links = html_to_page(body.decode("utf-8", "ignore"), final)
        html = body.decode("utf-8", "ignore")
        if not markdown and any(urlparse(link).path.lower().endswith(".pdf") for link in links):
            markdown = "[Embedded PDF]"
        shell = needs_javascript(html, markdown)
        pages.append({"markdown": markdown, "metadata": {"sourceURL": final, "title": title, "statusCode": status, "needs_javascript": shell}, "links": links[:200]})
        if depth <= cfg["FREE_CRAWL_DEPTH"]:
            menu_page = classify_page(final, title, markdown) == "menu"
            for link in links:
                link = urldefrag(link)[0]
                lower = link.lower().split("?")[0]
                if link in seen or not link.startswith(("http://", "https://")) or lower.endswith(SKIP_EXT):
                    continue
                other = (urlparse(link).hostname or "").lower()
                if any(other.endswith(s) for s in SOCIAL_HOSTS):
                    continue
                if menu_page and lower.endswith(".pdf") and _same_site(link, host):
                    queue.append((0, depth + 1, link))
                elif depth < cfg["FREE_CRAWL_DEPTH"] and (_same_site(link, host) or lower.endswith(".pdf") and _score(link) == 0):
                    queue.append((_score(link), depth + 1, link))
        time.sleep(cfg["FREE_CRAWL_DELAY_SECONDS"])
    return {"pages": pages, **judge(pages), "fetched": len(pages)}


def judge(pages):
    """Accept only when menu evidence exists: a menu-looking page with real text, or a page with several prices. Else Firecrawl takes over."""
    if not pages:
        return {"accepted": False, "reason": "no pages could be fetched"}
    for page in pages:
        meta = page["metadata"]
        if classify_page(meta["sourceURL"], meta.get("title", ""), page["markdown"]) == "menu":
            if any(urlparse(link).path.lower().endswith(".pdf") and _same_site(link, urlparse(meta["sourceURL"]).hostname or "")
                   for link in page.get("links", [])):
                return {"accepted": True, "reason": "menu page links to PDF documents"}
    if sum(_text_chars(p["markdown"]) for p in pages) < 800:
        shell = any(p["metadata"].get("needs_javascript") for p in pages)
        return {"accepted": False, "reason": "the site is a JavaScript app (needs rendering)" if shell else "pages have almost no text"}
    for page in pages:
        meta, md = page["metadata"], page["markdown"]
        if _text_chars(md) >= 200 and (classify_page(meta["sourceURL"], meta.get("title", ""), md) == "menu" or len(PRICE.findall(md)) >= 5):
            return {"accepted": True, "reason": "menu page found"}
    return {"accepted": False, "reason": "no menu page found in plain HTML"}
