import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, ValidationError

from .contracts import Identity
from .cache_keys import cache_digest
from .providers import ProviderError


MARKET_PROMPT_VERSION = 2
MARKET_MAX_OUTPUT_TOKENS = 20000
MARKET_MAX_TOOL_CALLS = 10

SourceType = Literal[
    "official_site", "google_places", "directory", "review_site", "tourism",
    "editorial", "forum", "social", "other",
]
MarketRole = Literal[
    "subject", "direct_competitor", "affiliated_competitor", "occasion_competitor",
    "web_only_candidate", "directory", "editorial", "irrelevant",
]


class MarketResult(BaseModel, extra="forbid"):
    name: str
    url: str
    source_domain: str
    source_type: SourceType
    market_role: MarketRole
    verified_by_places: bool
    observation: str
    source_supported: bool


class RejectedResult(BaseModel, extra="forbid"):
    name: str
    url: str
    reason: Literal["wrong location", "irrelevant", "ambiguous", "stale", "duplicate"]


class MarketSearch(BaseModel, extra="forbid"):
    query_id: str
    query: str
    search_completed: bool
    results: list[MarketResult]
    rejected_results: list[RejectedResult]


class VisibleBusiness(BaseModel, extra="forbid"):
    name: str
    market_role: MarketRole
    verified_by_places: bool
    distinct_query_count: int = Field(ge=0)
    distinct_domain_count: int = Field(ge=0)
    observation: str
    source_urls: list[str]


class RepeatedBusiness(BaseModel, extra="forbid"):
    name: str
    distinct_query_count: int = Field(ge=2)
    distinct_domain_count: int = Field(ge=0)
    observation: str
    source_urls: list[str]


class MarketObservation(BaseModel, extra="forbid"):
    observation: str
    source_urls: list[str]


class EventSignal(BaseModel, extra="forbid"):
    business: str
    signal: str
    market_role: MarketRole
    source_urls: list[str]


class MarketGap(BaseModel, extra="forbid"):
    inference: Literal[True]
    observation: str
    why_it_may_be_a_gap: str
    source_urls: list[str]


class SubjectVisibility(BaseModel, extra="forbid"):
    observation: str
    distinct_query_count: int = Field(ge=0)
    source_urls: list[str]


class MarketSnapshot(BaseModel, extra="forbid"):
    visible_businesses: list[VisibleBusiness]
    repeated_businesses: list[RepeatedBusiness]
    customer_occasions_observed: list[MarketObservation]
    common_offers: list[MarketObservation]
    event_or_catering_signals: list[EventSignal]
    possible_market_gaps: list[MarketGap]
    subject_visibility_observations: list[SubjectVisibility]
    confidence: Literal["high", "moderate", "low"]
    limitations: list[str]


class MarketResearch(BaseModel, extra="forbid"):
    subject: str
    location: str
    grounding_confirmed: bool
    searches: list[MarketSearch] = Field(min_length=5, max_length=5)
    market_snapshot: MarketSnapshot


def _normalized_url(value):
    try:
        return str(HttpUrl(value))
    except (TypeError, ValidationError):
        return None


def _source_urls(payload):
    urls = set()
    for item in payload.get("output", []) if isinstance(payload, dict) else []:
        if item.get("type") == "web_search_call":
            action = item.get("action") or {}
            urls.update(source.get("url") for source in action.get("sources") or [])
            urls.add(action.get("url"))
        elif item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") != "output_text":
                    continue
                urls.update(annotation.get("url") for annotation in part.get("annotations") or []
                            if annotation.get("type") == "url_citation")
    return {normalized for value in urls if (normalized := _normalized_url(value))}


def _result_source_urls(result):
    """Use the validated model output as a provenance fallback.

    Some grounded responses include URLs in the structured JSON but omit the
    provider's separate source list. Those URLs still need evidence records.
    """
    urls = set()
    for search in result.searches:
        for item in search.results:
            urls.add(item.url)
    snapshot = result.market_snapshot
    for collection_name in (
        "visible_businesses", "repeated_businesses", "customer_occasions_observed",
        "common_offers", "event_or_catering_signals", "possible_market_gaps",
        "subject_visibility_observations",
    ):
        for item in getattr(snapshot, collection_name):
            urls.update(getattr(item, "source_urls", []))
    return {normalized for value in urls if (normalized := _normalized_url(value))}


def _text_parts(payload):
    return [
        part.get("text", "")
        for item in payload.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    ]


def _location(identity: Identity, place_context):
    data = (place_context or {}).get("location") or {}
    state_names = {
        "WA": "Washington", "OR": "Oregon", "CA": "California", "ID": "Idaho",
        "AK": "Alaska", "BC": "British Columbia",
    }
    state = str(data.get("state") or "")
    country = str(data.get("country") or "")
    if state.upper() in state_names:
        state = state_names[state.upper()]
    if country.upper() in {"US", "USA"}:
        country = "United States"
    values = [data.get("city"), state, country]
    location = ", ".join(str(value) for value in values if value)
    return location or identity.address or ""


def _queries(location):
    return [
        ("q1", f'"{{subject}}" {location}'),
        ("q2", f"bars and restaurants in {location}"),
        ("q3", f"best casual dinner {location}"),
        ("q4", f"breakfast and lunch {location}"),
        ("q5", f"catering, events, and private dining {location}"),
    ]


def _prompt(identity, location, competitors, occasions, queries):
    verified = [
        {"name": item.identity.name, "place_id": item.identity.restaurant_id,
         "address": item.identity.address}
        for item in competitors
    ]
    return f"""You are performing Step 13: Local Market Research for a restaurant competitive-intelligence workflow.

Use live web search. Do not use memory. Only report facts supported by returned sources. Do not invent rankings, businesses, services, prices, demand, ownership, or operating status.

SUBJECT
Name: {identity.name}
Address: {identity.address or ''}
Location: {location}
Category: {', '.join(identity.types)}
Website: {str(identity.website) if identity.website else ''}

Known customer occasions:
{json.dumps(occasions, ensure_ascii=False)}

Verified Google Places competitors:
{json.dumps(verified, ensure_ascii=False)}

Run exactly these five searches:
{json.dumps([query for _, query in queries], ensure_ascii=False)}

SEARCH RULES
- Keep every search tied to the supplied location. Reject results from other cities or states.
- Do not treat multiple URLs from one domain as independent market evidence.
- Do not claim search-engine rankings. There is no position field in this task; never invent one.
- The subject restaurant is never a competitor.
- Businesses sharing ownership with the subject are affiliated_competitor.
- Businesses absent from the verified Google Places list are web_only_candidate unless they are a directory, editorial, or irrelevant source.
- Directories, tourism pages, review sites, forums, and articles are sources, not competitors by themselves.
- A business is repeated only when it appears in at least two different search queries.
- Count distinct queries and distinct source domains.
- Possible market gaps are cautious inferences and must be labeled as such.
- Set grounding_confirmed true only if live search actually returned sources.
- Use source URLs for every factual observation. Reject unsupported claims.

Return only valid JSON matching the supplied schema. Use query_id values q1 through q5 in order. Include rejected results when a source is wrong-location, irrelevant, ambiguous, stale, or a duplicate. Keep the output concise enough to remain complete."""


def _cache_path(cache_dir, identity, location, competitors, model):
    if cache_dir is None:
        return None
    key = [
        MARKET_PROMPT_VERSION, identity.restaurant_id, identity.name, identity.address,
        location, model, [(item.identity.restaurant_id, item.identity.name) for item in competitors],
    ]
    digest = cache_digest("market-research", MARKET_PROMPT_VERSION, *key)
    return Path(cache_dir) / "market-research" / f"{digest}.json"


def _legacy_cache_path(cache_dir, identity, location, competitors, model):
    if cache_dir is None:
        return None
    key = [
        MARKET_PROMPT_VERSION, identity.restaurant_id, identity.name, identity.address,
        location, model, [(item.identity.restaurant_id, item.identity.name) for item in competitors],
    ]
    digest = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return Path(cache_dir) / "market-research" / f"{digest}.json"


def _load_cache(path):
    if path is None:
        return None
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("version") != MARKET_PROMPT_VERSION:
            return None
        result = MarketResearch.model_validate(saved["result"]).model_dump(mode="json")
        result.update({
            "retrieved_at": saved.get("retrieved_at"),
            "cache_status": "reused",
            "cited_source_urls": saved.get("cited_source_urls", []),
        })
        return result
    except (FileNotFoundError, OSError, ValueError, TypeError, ValidationError, KeyError):
        return None


def _save_cache(path, result, raw_response, cited_urls):
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{datetime.now(UTC).timestamp()}.tmp")
        temporary.write_text(json.dumps({
            "version": MARKET_PROMPT_VERSION,
            "retrieved_at": result["retrieved_at"],
            "result": {key: value for key, value in result.items()
                       if key not in {"retrieved_at", "cache_status", "cited_source_urls"}},
            "cited_source_urls": sorted(cited_urls),
            "raw_response": raw_response,
        }, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    except OSError as error:
        raise ProviderError("Could not save the local market research cache.") from error


def research_market(identity, competitors, providers, cache_dir=None, place_context=None,
                    observations=None, dna=None):
    api_key = providers.credentials.get("OPENAI_API_KEY")
    if not api_key:
        raise ProviderError("Set OPENAI_API_KEY to research the local market.")
    model = providers.credentials.get("OPENAI_DEFAULT_MODEL") or "gpt-5-mini"
    location = _location(identity, place_context)
    queries = [(query_id, query.replace("{subject}", identity.name))
               for query_id, query in _queries(location)]
    occasions = {
        "website_observations": (observations or [])[:20],
        "restaurant_profile": dna or {},
    }
    path = _cache_path(cache_dir, identity, location, competitors, model)
    for candidate_path in (path, _legacy_cache_path(cache_dir, identity, location, competitors, model)):
        cached = _load_cache(candidate_path)
        if cached is not None:
            return cached, True

    payload = providers.openai_response(
        operation="Research local market",
        headers={"Authorization": f"Bearer {api_key}"},
        background=True,
        payload={
            "model": model, "store": False,
            "max_output_tokens": MARKET_MAX_OUTPUT_TOKENS,
            "max_tool_calls": MARKET_MAX_TOOL_CALLS,
            "tools": [{"type": "web_search"}], "tool_choice": "required",
            "include": ["web_search_call.action.sources"],
            "instructions": _prompt(identity, location, competitors, occasions, queries),
            "input": json.dumps({"subject": identity.name, "location": location,
                                  "queries": [{"query_id": key, "query": value}
                                              for key, value in queries]}, ensure_ascii=False),
            "text": {"format": {"type": "json_schema", "name": "local_market_research",
                                  "strict": True, "schema": MarketResearch.model_json_schema()}},
        },
    )
    if not isinstance(payload, dict) or payload.get("status") != "completed":
        raise ProviderError("OpenAI did not complete local market research.")
    try:
        result = MarketResearch.model_validate_json("".join(_text_parts(payload)))
    except ValidationError as error:
        raise ProviderError("OpenAI returned an invalid local market research result.") from error
    cited_urls = _source_urls(payload) | _result_source_urls(result)
    result_data = result.model_dump(mode="json")
    result_data.update({
        "retrieved_at": datetime.now(UTC).isoformat(),
        "cache_status": "refreshed",
        "cited_source_urls": sorted(cited_urls),
    })
    _save_cache(path, result_data, payload, cited_urls)
    return result_data, False
