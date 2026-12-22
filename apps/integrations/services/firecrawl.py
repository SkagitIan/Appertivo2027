"""Firecrawl v2 crawl adapter.

Reference: https://docs.firecrawl.dev/features/crawl (checked Dec 8 2026). Key rules:
- always send `limit` (default is 10,000 and Firecrawl returns 402 when credits can't cover it);
- poll `GET /crawl/{id}` until `status` is terminal, then follow `next` while pages return data;
- results expire after 24 hours, so callers must store pages immediately;
- `GET /crawl/{id}/errors` lists pages Firecrawl failed to scrape and robots.txt blocks;
- webhooks are signed with HMAC-SHA256 in `X-Firecrawl-Signature: sha256=<hex>`.
"""
import hashlib
import hmac
import re
from urllib.parse import urlparse

import requests
from django.conf import settings

from apps.integrations.services.provider_errors import (
    ProviderError, configured_cost, error_from_exception, error_from_response, finish_log, start_log,
)
from apps.integrations.services.places import IntegrationNotConfigured

PROVIDER = "firecrawl"
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}

# Pathname regexes (RE2: no look-around). The start URL "/" must match or the crawl may return nothing.
INCLUDE_PATHS = [
    r"^/$", r"about", r"story", r"history", r"menu", r"food", r"drink", r"beverage", r"wine", r"cocktail",
    r"brunch", r"lunch", r"dinner", r"breakfast", r"happy-hour", r"kids", r"bar", r"order", r"catering",
    r"private", r"group", r"events?/?$", r"specials", r"\.pdf$",
]
EXCLUDE_PATHS = [
    r"privacy", r"careers", r"jobs", r"checkout", r"cart", r"login", r"account", r"terms", r"accessibility",
    r"gift-?card", r"events?/.+", r"calendar/.+", r"blog/.+", r"news/.+", r"wp-json", r"feed",
]


class FirecrawlService:
    def __init__(self, api_key=None, base_url=None, timeout=None, session=None):
        self.api_key = api_key if api_key is not None else settings.FIRECRAWL_API_KEY
        self.base_url = (base_url or settings.FIRECRAWL_BASE_URL).rstrip("/")
        self.timeout = timeout or settings.FIRECRAWL_TIMEOUT
        self.http = session or requests

    def _headers(self):
        if not self.api_key:
            raise IntegrationNotConfigured("Set FIRECRAWL_API_KEY to crawl restaurant websites.")
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def crawl_body(self, url, *, limit, depth, webhook_url=None, webhook_metadata=None, include_links=True):
        if not limit or limit < 1:
            raise ValueError("A positive crawl page limit is required.")
        include = list(INCLUDE_PATHS)
        start_path = urlparse(url).path.rstrip("/")
        if start_path:
            include.insert(0, "^" + re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", start_path))  # the restaurant's own page and its sub-pages
        body = {
            "url": url,
            "limit": int(limit),
            "maxDiscoveryDepth": int(depth),
            "includePaths": include,
            "excludePaths": EXCLUDE_PATHS,
            "sitemap": "include",
            "crawlEntireDomain": True,
            # Off-site links (maps, Yelp, ordering, other restaurants) cost credits and are never this restaurant's pages.
            "allowExternalLinks": False,
            "allowSubdomains": False,
            "ignoreQueryParameters": False,
            "scrapeOptions": {
                # "links" lists every link on the page, footer included, so social profiles survive onlyMainContent.
                "formats": ["markdown", "links"] if include_links else ["markdown"],
                "onlyMainContent": True,
                "parsers": ["pdf"],
                "removeBase64Images": True,
                "blockAds": True,
            },
        }
        if webhook_url:
            body["webhook"] = {"url": webhook_url, "metadata": webhook_metadata or {}, "events": ["completed"]}
        return body

    def start_crawl(self, url, *, limit, depth, webhook_url=None, webhook_metadata=None, include_links=True):
        """Start a crawl and return (job_id, IntegrationRequest). Raises ProviderError on failure."""
        body = self.crawl_body(url, limit=limit, depth=depth, webhook_url=webhook_url, webhook_metadata=webhook_metadata, include_links=include_links)
        log = start_log(PROVIDER, "crawl_start", {"url": url, "limit": limit, "depth": depth, "webhook": bool(webhook_url)})
        try:
            response = self.http.post(f"{self.base_url}/crawl", headers=self._headers(), json=body, timeout=self.timeout)
            if response.status_code >= 400:
                raise error_from_response(PROVIDER, response, "crawl start")
            data = response.json()
            job_id = data.get("id") or ""
            if not job_id:
                raise ProviderError("Firecrawl did not return a crawl ID.", provider=PROVIDER, retryable=True)
            finish_log(log, "started", response_metadata={"job_id": job_id, "http_status": response.status_code})
            return job_id, log
        except IntegrationNotConfigured:
            finish_log(log, "failed", error="FIRECRAWL_API_KEY is not configured.")
            raise
        except Exception as exc:
            error = error_from_exception(PROVIDER, exc, "crawl start")
            finish_log(log, "failed", error=error)
            raise error from exc

    def _get(self, url):
        try:
            response = self.http.get(url, headers=self._headers(), timeout=self.timeout)
        except IntegrationNotConfigured:
            raise
        except Exception as exc:
            raise error_from_exception(PROVIDER, exc, "crawl status") from exc
        if response.status_code >= 400:
            raise error_from_response(PROVIDER, response, "crawl status")
        return response.json()

    def get_crawl(self, job_id):
        """Return crawl status; once terminal, include every page by following `next`."""
        first = self._get(f"{self.base_url}/crawl/{job_id}")
        status = str(first.get("status", "")).lower()
        result = {
            "status": status, "total": first.get("total"), "completed": first.get("completed"),
            "credits_used": first.get("creditsUsed"), "pages": [],
        }
        if status not in TERMINAL_STATUSES:
            return result
        pages = list(first.get("data") or [])
        next_url, last_batch = first.get("next"), first.get("data") or []
        seen_next = set()
        # Docs: follow `next` while it is present and the last page returned data. Never loop on `next` alone.
        while next_url and last_batch and next_url not in seen_next:
            seen_next.add(next_url)
            batch = self._get(next_url)
            last_batch = batch.get("data") or []
            pages.extend(last_batch)
            next_url = batch.get("next")
        result["pages"] = pages
        from apps.integrations.services.provider_errors import update_log

        update_log(PROVIDER, "crawl_start", "job_id", job_id, "succeeded" if status == "completed" else status or "finished",
                   response_metadata={"crawl_status": status, "total": result["total"], "completed": result["completed"], "credits_used": result["credits_used"], "pages": len(pages)},
                   raw={"pages": [{"url": (pg.get("metadata") or {}).get("sourceURL") or (pg.get("metadata") or {}).get("url"), "status": (pg.get("metadata") or {}).get("statusCode"),
                                   "chars": len(str(pg.get("markdown") or ""))} for pg in pages[:200] if isinstance(pg, dict)]})
        return result

    def get_errors(self, job_id):
        try:
            data = self._get(f"{self.base_url}/crawl/{job_id}/errors")
        except ProviderError:
            return {"errors": [], "robotsBlocked": []}
        return {"errors": data.get("errors") or [], "robotsBlocked": data.get("robotsBlocked") or []}

    @staticmethod
    def estimated_cost(page_count):
        rate = configured_cost(settings.FIRECRAWL_COST_PER_PAGE_USD)
        return rate * page_count if rate is not None else None


def verify_webhook_signature(raw_body, signature_header, secret):
    """Timing-safe check of `X-Firecrawl-Signature: sha256=<hex>`."""
    if not secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.split("=", 1)[1].strip())
