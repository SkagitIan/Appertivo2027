"""SerpAPI search adapter (https://serpapi.com/search-api). Engines used: google, google_news."""
import requests
from django.conf import settings

from apps.integrations.services.places import IntegrationNotConfigured
from apps.integrations.services.provider_errors import (
    ProviderError, bounded_raw, configured_cost, error_from_exception, error_from_response, finish_log, keep_until, start_log,
)

PROVIDER = "serpapi"
SUPPORTED_ENGINES = {"google", "google_news"}


def _source_name(value):
    if isinstance(value, dict):
        return str(value.get("name") or "")
    return str(value or "")


def normalize_results(engine, payload):
    """Return organic results as plain dicts: position, title, link, snippet, source, published_text, raw."""
    key = "news_results" if engine == "google_news" else "organic_results"
    rows = []
    for index, item in enumerate(payload.get(key) or [], start=1):
        if not isinstance(item, dict):
            continue
        # Google News can group stories; take the highlight, or the first story of the group.
        if not item.get("link") and isinstance(item.get("stories"), list) and item["stories"]:
            item = {**item["stories"][0], "position": item.get("position")}
        link = item.get("link") or ""
        if not link:
            continue
        rows.append({
            "position": int(item.get("position") or index),
            "title": str(item.get("title") or "")[:500],
            "link": link[:1000],
            "snippet": str(item.get("snippet") or ""),
            "source": _source_name(item.get("source"))[:200],
            "published_text": str(item.get("date") or "")[:120],
            "raw": item,
        })
    return rows


class SerpApiService:
    def __init__(self, api_key=None, base_url=None, timeout=None, session=None):
        self.api_key = api_key if api_key is not None else settings.SERPAPI_API_KEY
        self.base_url = base_url or settings.SERPAPI_BASE_URL
        self.timeout = timeout or settings.SERPAPI_TIMEOUT
        self.http = session or requests

    def search(self, query, *, engine="google", location=None, num=10):
        if engine not in SUPPORTED_ENGINES:
            raise ValueError(f"Unsupported SerpAPI engine: {engine}")
        if not self.api_key:
            raise IntegrationNotConfigured("Set SERPAPI_API_KEY to collect search results.")
        params = {"engine": engine, "q": query, "hl": "en", "gl": "us"}
        if engine == "google":
            params["num"] = num
            if location:
                params["location"] = location
        cost = configured_cost(settings.SERPAPI_COST_PER_SEARCH_USD)
        # The API key travels as a query parameter; it is added only to the outbound request, never logged.
        log = start_log(PROVIDER, f"search_{engine}", {"query": query[:300], "location": location or ""}, estimated_cost=cost)
        try:
            response = self.http.get(self.base_url, params={**params, "api_key": self.api_key}, timeout=self.timeout)
            if response.status_code >= 400:
                raise error_from_response(PROVIDER, response, "search")
            payload = response.json()
            if payload.get("error"):
                message = str(payload["error"])
                if "hasn't returned any results" in message.lower():
                    payload = {}
                else:
                    blocking = "run out of searches" in message.lower() or "invalid api key" in message.lower()
                    raise ProviderError(f"serpapi search failed: {message[:300]}", provider=PROVIDER, blocking=blocking)
            results = normalize_results(engine, payload)
            finish_log(log, "succeeded", response_metadata={"result_count": len(results), "http_status": response.status_code}, raw=bounded_raw(payload))
            log.retention_expires_at = keep_until()
            log.save(update_fields=["retention_expires_at"])
            return results, log
        except Exception as exc:
            error = error_from_exception(PROVIDER, exc, "search")
            finish_log(log, "failed", error=error)
            raise error from exc
