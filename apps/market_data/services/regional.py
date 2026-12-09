"""Regional culinary profile: one grounded OpenAI web-search call per town, shared by every restaurant there.

This is data collection. The model describes the area from public sources (local press, best-of lists, tourism
and event pages, forums); it is never shown our competitor data, so later analysis can compare the two.
Every finding keeps its source URLs. Findings without sources are stored as inferences, and unmet-demand
findings need two independent sources to count as sourced.
"""
import json
from datetime import timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.models import AIRequest
from apps.ai_engine.services.gateway import AIGateway
from apps.integrations.services.provider_errors import ProviderError
from apps.market_data.models import AcquisitionTask, RegionalFinding, RegionalProfile
from apps.market_data.services.outcomes import CostTally, Done, StopTask, Wait

PROMPT_VERSION = 2  # 2: adds `interests`, what diners here look for, with menu match terms
Status = AcquisitionTask.Status
Section = RegionalFinding.Section
Basis = RegionalFinding.Basis
SECTIONS = [choice for choice, _ in Section.choices if choice != Section.LOCAL_INTEREST]  # interests have their own list
INTEREST_KINDS = ["dish", "ingredient", "style", "trend"]

SECTION_GUIDE = {
    "identity": "What the area is known for as a food and drink destination: signature dishes, traditions, farms, fisheries, wineries, breweries.",
    "local_ingredient": "Local ingredients and products that restaurants feature or that locals expect to see (name the farm, bay or producer when sources do).",
    "local_favorite": "Specific dishes, drinks or places that locals, local press and best-of lists repeatedly name. Put the dish in dishes and the restaurant in venues.",
    "culinary_style": "The dominant cuisines, formats and price norms for a dinner out, and how common claims like local sourcing or scratch cooking are.",
    "dining_vibe": "The dining culture: casual or dressy, locals or visitors, early or late, family or date night, which occasions dominate.",
    "unmet_demand": "What people say the area lacks or wishes it had (a cuisine, late-night food, brunch, a kind of place). Needs at least two independent sources.",
    "seasonal": "Events, festivals, seasons and visitor peaks that change restaurant demand, with the months they fall in.",
    "recent_change": "Restaurant openings, closings, moves and food trends in the last 12 months, each with its date.",
}

FINDING_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["section", "title", "detail", "dishes", "venues", "months", "evidence_date", "source_urls", "basis"],
    "properties": {
        "section": {"type": "string", "enum": SECTIONS},
        "title": {"type": "string"},
        "detail": {"type": "string"},
        "dishes": {"type": "array", "items": {"type": "string"}},
        "venues": {"type": "array", "items": {"type": "string"}},
        "months": {"type": "array", "items": {"type": "integer"}},
        "evidence_date": {"type": ["string", "null"]},
        "source_urls": {"type": "array", "items": {"type": "string"}},
        "basis": {"type": "string", "enum": [Basis.SOURCED, Basis.INFERRED]},
    },
}
INTEREST_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["label", "kind", "detail", "match_terms", "months", "source_urls", "basis"],
    "properties": {
        "label": {"type": "string"},
        "kind": {"type": "string", "enum": INTEREST_KINDS},
        "detail": {"type": "string"},
        "match_terms": {"type": "array", "items": {"type": "string"}},
        "months": {"type": "array", "items": {"type": "integer"}},
        "source_urls": {"type": "array", "items": {"type": "string"}},
        "basis": {"type": "string", "enum": [Basis.SOURCED, Basis.INFERRED]},
    },
}
PROFILE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["area_summary", "trade_area", "findings", "interests"],
    "properties": {
        "area_summary": {"type": "string"},
        "trade_area": {"type": "array", "items": {"type": "string"}},
        "findings": {"type": "array", "items": FINDING_SCHEMA},
        "interests": {"type": "array", "items": INTEREST_SCHEMA},
    },
}


def _setting(name):
    return settings.MARKET_DATA[name]


def profile_prompt(region, anchor):
    place = ", ".join(part for part in (region.city, region.region, region.country_code) if part)
    anchor_facts = {}
    if anchor is not None:
        anchor_facts = {
            "example_address": anchor.address,
            "latitude": float(anchor.latitude) if anchor.latitude is not None else None,
            "longitude": float(anchor.longitude) if anchor.longitude is not None else None,
        }
    sections = "\n".join(f"- {key}: {text}" for key, text in SECTION_GUIDE.items())
    return f"""You are compiling a regional culinary profile for restaurant owners. Use web search and rely only on current, public, verifiable sources: local newspapers and food writers, city and tourism sites, event calendars, best-of lists, forums such as Reddit, and restaurant guides.

AREA
{place}
{json.dumps(anchor_facts, ensure_ascii=False) if anchor_facts else ""}
Other places share this name. Use only sources about this exact place (check the state and nearby towns); ignore anything about a different town with the same name.

TASK
1. area_summary: three or four plain sentences on how this area eats and drinks out.
2. trade_area: the town plus the nearby towns its diners and visitors realistically come from.
3. findings: as many findings as the sources support, in these sections:
{sections}
4. interests: 10 to 15 things diners in this area look for when they eat out here: signature dishes (kind "dish"), local ingredients and producers ("ingredient"), cooking styles and formats ("style", e.g. wood-fired, farm-to-table, brewpub fare) and dining trends ("trend", e.g. happy hour, brunch, plant-based). Pick what is distinctive to this area or clearly popular here, not generic restaurant categories.
   - label: two to four words a restaurant owner would recognize. detail: one sentence on why it matters here.
   - match_terms: 2 to 8 lower-case words or short phrases a menu would print for it (e.g. "oyster", "oysters", "samish bay"; "wood-fired", "wood fired", "alder"). Avoid words so broad they match most menus.
   - months: 1-12 when it is seasonal, otherwise empty. source_urls and basis as for findings.

RULES FOR EVERY FINDING
- title: one short, specific line. detail: one to three sentences with the specifics the sources give.
- dishes: dishes, drinks or ingredients named, lower case (empty if none). venues: restaurant or business names named (empty if none).
- months: numbers 1-12 when the finding is tied to a time of year, otherwise empty.
- evidence_date: the publication or event date of the newest supporting source, as written there (null if none).
- source_urls: the pages you relied on. basis "sourced" only when those pages support the finding; otherwise "inferred".
- unmet_demand needs two independent sources (different sites) to be "sourced".
- Do not invent statistics, rankings, dates or quotes. Leave a field empty rather than guess.
- Skip closed businesses unless the closing itself is the finding."""


def _cached_profile(region):
    return RegionalProfile.objects.filter(region=region, prompt_version=PROMPT_VERSION, expires_at__gt=timezone.now()).first()


def has_fresh_profile(region):
    return _cached_profile(region) is not None


def _clear_remote(task):
    task.remote_job_id, task.remote_started_at = "", None
    task.save(update_fields=["remote_job_id", "remote_started_at", "estimated_cost_usd", "cost_unknown"])


def run_region_profile(task):
    region, run = task.region, task.run
    if not task.remote_job_id:  # force_refresh does not redo the profile while it is fresh
        cached = _cached_profile(region)
        if cached:
            return Done(Status.CACHED, f"Reused culinary profile from {cached.created_at:%b %d, %Y}.")
    gateway = AIGateway()
    if not task.remote_job_id:
        started = gateway.submit_background(
            profile_prompt(region, run.subject), task_category="structured", response_schema=PROFILE_SCHEMA,
            max_output_tokens=_setting("REGION_PROFILE_MAX_OUTPUT_TOKENS"),
            tools=[{"type": "web_search", "search_context_size": _setting("REGION_PROFILE_SEARCH_CONTEXT")}],
            strict=False,  # web search with non-strict JSON, as in competitor discovery; output is validated here
            organization=run.organization, restaurant=run.restaurant, user=run.initiated_by,
        )
        task.remote_job_id = f"{started['request_id']}|{started['response_id']}"
        task.remote_started_at = timezone.now()
        task.save(update_fields=["remote_job_id", "remote_started_at"])
        return Wait(_setting("OPENAI_POLL_SECONDS"), "Researching the area's food scene.")
    request_id, response_id = task.remote_job_id.split("|", 1)
    try:
        result = gateway.collect_background(request_id, response_id, response_schema=PROFILE_SCHEMA)
    except Exception:
        _clear_remote(task)
        raise
    if result is None:
        waited = (timezone.now() - task.remote_started_at).total_seconds() if task.remote_started_at else 0
        if waited > _setting("OPENAI_MAX_WAIT_SECONDS"):
            _clear_remote(task)
            raise ProviderError("Regional profile search did not finish in time.", provider="openai", retryable=True)
        return Wait(_setting("OPENAI_POLL_SECONDS"), f"Researching the area's food scene ({int(waited)}s).")
    tally = CostTally()
    record = AIRequest.objects.filter(request_id=request_id).first()
    tally.add(record.estimated_cost_usd if record else None)
    tally.apply(task)
    payload = result.get("structured_output")
    if not isinstance(payload, dict) or not isinstance(payload.get("findings"), list):
        _clear_remote(task)
        raise StopTask("Regional profile search returned output that was not valid JSON.")
    profile = save_profile(region, run.subject, payload, result, record)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    counts = profile.findings.filter(basis=Basis.SOURCED).count(), profile.findings.count()
    return Done(Status.SUCCEEDED, f"{counts[1]} findings ({counts[0]} sourced).")


def _urls(values):
    urls = []
    for value in values if isinstance(values, list) else []:
        text = str(value or "").strip()
        parsed = urlparse(text)
        if parsed.scheme in {"http", "https"} and parsed.netloc and text not in urls:
            urls.append(text[:1000])
    return urls


def _strings(values, limit=200):
    return [str(value).strip()[:limit] for value in (values if isinstance(values, list) else []) if str(value or "").strip()]


def clean_finding(item):
    """Validate one finding. Returns a dict for RegionalFinding, or None to drop it."""
    if not isinstance(item, dict) or item.get("section") not in SECTIONS or not str(item.get("title") or "").strip():
        return None
    sources = _urls(item.get("source_urls"))
    basis = Basis.SOURCED if item.get("basis") == Basis.SOURCED and sources else Basis.INFERRED
    if item["section"] == Section.UNMET_DEMAND and len({urlparse(url).netloc.lower().removeprefix("www.") for url in sources}) < 2:
        basis = Basis.INFERRED
    months = sorted({int(m) for m in item.get("months") or [] if isinstance(m, (int, float)) and 1 <= int(m) <= 12})
    return {
        "section": item["section"], "title": str(item["title"]).strip()[:300], "detail": str(item.get("detail") or "").strip(),
        "dishes": [dish.lower() for dish in _strings(item.get("dishes"))], "venues_named": _strings(item.get("venues")),
        "months": months, "evidence_date": str(item.get("evidence_date") or "")[:60], "source_urls": sources, "basis": basis,
    }


def clean_interest(item):
    """Validate one interest into a local_interest finding; its match terms go in `dishes`. None drops it."""
    if not isinstance(item, dict) or not str(item.get("label") or "").strip():
        return None
    terms = [term.lower() for term in _strings(item.get("match_terms"), 60) if len(term.strip()) >= 3][:8]
    if not terms:
        return None
    sources = _urls(item.get("source_urls"))
    months = sorted({int(m) for m in item.get("months") or [] if isinstance(m, (int, float)) and 1 <= int(m) <= 12})
    return {
        "section": Section.LOCAL_INTEREST, "title": str(item["label"]).strip()[:300], "detail": str(item.get("detail") or "").strip(),
        "dishes": terms, "venues_named": [], "months": months, "evidence_date": "", "source_urls": sources,
        "basis": Basis.SOURCED if item.get("basis") == Basis.SOURCED and sources else Basis.INFERRED,
        "kind": item.get("kind") if item.get("kind") in INTEREST_KINDS else "",
    }


def save_profile(region, anchor, payload, result, ai_record):
    profile = RegionalProfile.objects.create(
        region=region, anchor_venue=anchor, provider=result.get("provider", ""), model=result.get("model", ""),
        prompt_version=PROMPT_VERSION, area_summary=str(payload.get("area_summary") or "")[:4000],
        trade_area=_strings(payload.get("trade_area")), raw_response=payload, ai_request=ai_record,
        expires_at=timezone.now() + timedelta(days=_setting("REGION_PROFILE_CACHE_DAYS")),
    )
    findings = [clean for clean in (clean_finding(item) for item in payload.get("findings") or []) if clean]
    findings += [clean for clean in (clean_interest(item) for item in payload.get("interests") or []) if clean]
    RegionalFinding.objects.bulk_create([RegionalFinding(profile=profile, position=index, **finding) for index, finding in enumerate(findings, start=1)])
    return profile
