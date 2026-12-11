"""National food trends: one grounded OpenAI web-search call a month, shared by every restaurant.

Data collection only. The model is asked what is trending in US restaurants and home cooking right now (dishes, ingredients, flavors,
formats, drinks), from current public sources (trade press, food writers, industry surveys, social and search trends). It never sees
customer data. Every finding keeps its source links; findings without sources are stored as inferred. Spend is bounded: one call per
period (cached MARKET_DATA_FOOD_TRENDS_CACHE_DAYS days), a capped output, and `plan` previews without calling.
"""
import time
from datetime import timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.models import AIRequest
from apps.ai_engine.services.gateway import AIGateway
from apps.market_data.models import FoodTrendProfile

PROMPT_VERSION = 1
KINDS = ["dish", "ingredient", "flavor", "format", "drink", "dessert", "dietary"]
MOMENTUM = ["rising", "steady", "fading"]

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["summary", "trends"],
    "properties": {
        "summary": {"type": "string"},
        "trends": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["label", "kind", "detail", "why_it_works", "match_terms", "momentum", "source_urls", "basis"],
            "properties": {
                "label": {"type": "string"}, "kind": {"type": "string", "enum": KINDS}, "detail": {"type": "string"},
                "why_it_works": {"type": "string"}, "match_terms": {"type": "array", "items": {"type": "string"}},
                "momentum": {"type": "string", "enum": MOMENTUM}, "source_urls": {"type": "array", "items": {"type": "string"}},
                "basis": {"type": "string", "enum": ["sourced", "inferred"]}}}}},
}


def _cfg(name):
    return settings.MARKET_DATA[name]


def period_now(now=None):
    return (now or timezone.now()).strftime("%Y-%m")


def prompt(period):
    return f"""You are compiling a food-trends brief for independent restaurant owners in the United States. Use web search and rely only on current, public, verifiable sources: restaurant trade press, food writers and critics, industry surveys and trend reports, major chains' menu launches, grocery and supplier trend notes, and search or social trend coverage. Prefer sources from the last 12 months; today is in {period}.

TASK
1. summary: three or four plain sentences on where US restaurant food and drink is heading right now.
2. trends: 15 to 25 specific, current trends an independent restaurant could act on with a special or a menu tweak: dishes (kind "dish"), ingredients ("ingredient"), flavor profiles ("flavor"), formats and ways of serving ("format", e.g. shareable plates, build-your-own, lunch combos), drinks ("drink"), desserts ("dessert"), dietary directions ("dietary", e.g. high-protein, plant-forward, gluten-free).
   - label: two to five words an owner would recognize. detail: one or two sentences with the specifics the sources give.
   - why_it_works: one sentence on why it works for an operator (cost, craveability, social appeal, simplicity), not just why diners like it.
   - match_terms: 2 to 8 lower-case words a menu would print for it (for example "hot honey", "birria", "smash"). Avoid words so broad they match most menus.
   - momentum: "rising", "steady" or "fading" as the sources describe it.
   - source_urls: the pages you relied on. basis "sourced" only when those pages support the trend; otherwise "inferred".
RULES
- Do not invent statistics, rankings, dates or quotes. Leave a field empty rather than guess.
- Skip anything only relevant to large chains with special equipment or supply.
- Include a mix: a few fast-rising, several steady, and any clearly fading ones so owners know what to avoid."""


def _urls(values):
    urls = []
    for value in values if isinstance(values, list) else []:
        text = str(value or "").strip()
        parsed = urlparse(text)
        if parsed.scheme in {"http", "https"} and parsed.netloc and text not in urls:
            urls.append(text[:1000])
    return urls


def clean_trend(item):
    """One validated trend dict, or None to drop it."""
    if not isinstance(item, dict) or not str(item.get("label") or "").strip():
        return None
    terms = [str(t).strip().lower()[:60] for t in item.get("match_terms") or [] if len(str(t).strip()) >= 3][:8]
    sources = _urls(item.get("source_urls"))
    return {"label": str(item["label"]).strip()[:80], "kind": item.get("kind") if item.get("kind") in KINDS else "dish",
            "detail": str(item.get("detail") or "").strip()[:500], "why_it_works": str(item.get("why_it_works") or "").strip()[:300],
            "match_terms": terms, "momentum": item.get("momentum") if item.get("momentum") in MOMENTUM else "steady",
            "source_urls": sources, "basis": "sourced" if item.get("basis") == "sourced" and sources else "inferred"}


def current(now=None):
    """The newest profile that has not expired, or None."""
    return FoodTrendProfile.objects.filter(scope="national", expires_at__gt=now or timezone.now()).first()


def plan(now=None):
    """Free preview: whether a call would be made."""
    fresh = current(now)
    return {"period": period_now(now), "fresh": fresh is not None, "fresh_from": fresh.created_at if fresh else None, "planned_ai_calls": 0 if fresh else 1,
            "max_output_tokens": _cfg("FOOD_TRENDS_MAX_OUTPUT_TOKENS"), "cache_days": _cfg("FOOD_TRENDS_CACHE_DAYS")}


def refresh(*, force=False, gateway=None, sleep=time.sleep):
    """Make the one call (unless a fresh profile exists and not `force`), wait for it, validate and save. Returns the profile."""
    fresh = current()
    if fresh and not force:
        return fresh
    gateway = gateway or AIGateway()
    started = gateway.submit_background(
        prompt(period_now()), task_category="structured", response_schema=SCHEMA, max_output_tokens=_cfg("FOOD_TRENDS_MAX_OUTPUT_TOKENS"),
        tools=[{"type": "web_search", "search_context_size": _cfg("FOOD_TRENDS_SEARCH_CONTEXT")}], strict=False)
    deadline = time.monotonic() + _cfg("OPENAI_MAX_WAIT_SECONDS")
    result = None
    while result is None:
        if time.monotonic() > deadline:
            raise RuntimeError("The food-trends search did not finish in time.")
        sleep(_cfg("OPENAI_POLL_SECONDS"))
        result = gateway.collect_background(started["request_id"], started["response_id"], response_schema=SCHEMA)
    payload = result.get("structured_output")
    if not isinstance(payload, dict) or not isinstance(payload.get("trends"), list):
        raise RuntimeError("The food-trends search returned output that was not valid JSON.")
    trends = [t for t in (clean_trend(item) for item in payload["trends"]) if t]
    if not trends:
        raise RuntimeError("The food-trends search returned no usable trends.")
    return FoodTrendProfile.objects.create(
        scope="national", period=period_now(), prompt_version=PROMPT_VERSION, summary=str(payload.get("summary") or "")[:3000], findings=trends,
        raw_response=payload, provider=result.get("provider", ""), model=result.get("model", ""),
        ai_request=AIRequest.objects.filter(request_id=started["request_id"]).first(),
        expires_at=timezone.now() + timedelta(days=_cfg("FOOD_TRENDS_CACHE_DAYS")))
