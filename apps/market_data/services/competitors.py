"""Competitor discovery (one OpenAI web-search call) and resolution to Google places."""
import json
import re
from datetime import timedelta
from difflib import SequenceMatcher
from math import asin, cos, floor, radians, sin, sqrt

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.models import AIRequest
from apps.ai_engine.services.gateway import AIGateway
from apps.integrations.services.places import fetch_place_details, search_text_near, search_text_page
from apps.integrations.services.provider_errors import ProviderError
from apps.market_data.models import AcquisitionTask, CompetitorEntry, CompetitorSet, SearchCell
from apps.market_data.services import price_discovery
from apps.market_data.services.outcomes import CostTally, Done, StopTask, Wait
from apps.market_data.services.venues import apply_details, needs_details, upsert_from_search

PROMPT_VERSION = 1
MENU_PROMPT_VERSION = 104  # price checks: rivals chosen by what is on the menu, not by occasion
SWEEP_VERSION = 904  # staged 5/10/20-mile discovery; legacy rows are intentionally not reused
ADAPTIVE_SWEEP_VERSION = 903
Kind = AcquisitionTask.Kind
Status = AcquisitionTask.Status
OCCASIONS = [choice for choice, _ in CompetitorEntry.Occasion.choices]

DISCOVERY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["search_summary", "candidates"],
    "properties": {
        "search_summary": {"type": "string"},
        "candidates": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "address", "website_url", "occasion", "reason", "source_urls"],
            "properties": {
                "name": {"type": "string"},
                "address": {"type": "string"},
                "website_url": {"type": ["string", "null"]},
                "occasion": {"type": "string", "enum": OCCASIONS},
                "reason": {"type": "string"},
                "source_urls": {"type": "array", "items": {"type": "string"}},
            },
        }},
    },
}


def _setting(name):
    return settings.MARKET_DATA[name]


def sweep_strategy():
    """Return the configured PriceGap discovery strategy, failing closed to staged."""
    strategy = str(_setting("PRICE_CHECK_DISCOVERY_STRATEGY") or "staged").strip().lower()
    return strategy if strategy in {"staged", "adaptive", "legacy"} else "staged"


def sweep_version(strategy=None):
    return ADAPTIVE_SWEEP_VERSION if (strategy or sweep_strategy()) == "adaptive" else SWEEP_VERSION


def discovery_radii_miles():
    """Positive, increasing radius bands used by staged discovery."""
    configured = _setting("PRICE_CHECK_DISCOVERY_RADII_MILES")
    if isinstance(configured, str):
        configured = [value.strip() for value in configured.split(",")]
    values = []
    for value in configured or (5, 10, 20):
        try:
            miles = int(value)
        except (TypeError, ValueError):
            continue
        if miles > 0:
            values.append(miles)
    return tuple(sorted(set(values))) or (5, 10, 20)


def pricegap_max_distance_meters():
    """Cap PriceGap resolution at the final staged radius, even when an old env var is wider."""
    configured = int(_setting("PRICE_CHECK_MAX_DISTANCE_METERS"))
    staged = int(max(discovery_radii_miles()) * 1609.344)
    return min(configured, staged)


def normalized_name(value):
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def distance_meters(lat_a, lng_a, lat_b, lng_b):
    if None in (lat_a, lng_a, lat_b, lng_b):
        return None
    lat_a, lng_a, lat_b, lng_b = map(lambda v: radians(float(v)), (lat_a, lng_a, lat_b, lng_b))
    a = sin((lat_b - lat_a) / 2) ** 2 + cos(lat_a) * cos(lat_b) * sin((lng_b - lng_a) / 2) ** 2
    return int(2 * 6371000 * asin(sqrt(a)))


# Dish lanes: what the subject sells decides who it is compared with. (keywords in a dish name, lane label, what a guest would type into Google)
DISH_LANES = (
    (("prime rib",), "prime rib", "prime rib restaurant"),
    (("steak", "filet mignon", "ribeye", "rib eye", "striploin", "strip loin", "sirloin", "beef tenderloin", "t-bone", "porterhouse"), "steaks", "steakhouse"),
    (("burger",), "burgers", "burgers"),
    (("pasta", "spaghetti", "linguine", "fettuccine", "ravioli", "lasagna", "gnocchi", "alfredo", "marsala", "parmesan"), "pasta and Italian entrees", "Italian restaurant"),
    (("salmon", "halibut", "cod", "prawn", "shrimp", "crab", "oyster", "clam", "mussel", "scallop", "seafood", "tuna", "fish"), "seafood", "seafood restaurant"),
    (("pork chop", "lamb chop"), "chops", "chop house"),
    (("chicken",), "chicken dishes", "restaurants serving chicken"),
    (("fish & chips", "fish and chips"), "fish and chips", "fish and chips"),
)


def menu_lanes(subject):
    return [(label, query) for label, query, _ in price_discovery.groups(subject, DISH_LANES)]


def discovery_prompt(subject, count, by_menu=False):
    lanes = ", ".join(label for label, _ in menu_lanes(subject)) or subject.primary_type.replace("_", " ") or "the published menu"
    places = subject.places_normalized or {}
    attributes = places.get("service_attributes") or {}
    facts = {
        "name": subject.name, "address": subject.address, "website_url": subject.website or None,
        "primary_type": subject.primary_type, "types": places.get("types", []),
        "price_level": places.get("price_level"), "rating": places.get("rating"),
        "attributes": {key: attributes[key] for key in sorted(attributes)},
    }
    occasions = ", ".join(OCCASIONS)
    if by_menu:
        return f"""You are researching which nearby restaurants a diner would compare this restaurant's dishes and prices against. Use web search for current, verifiable public sources. Search the subject first, then its local market.

SUBJECT
{json.dumps(facts, ensure_ascii=False, separators=(",", ":"))}

TASK
Find nearby places a guest would compare this restaurant's DISHES and PRICES against. Prefer the same neighborhood and expand only when local choices are sparse. The subject's menu has these dish lanes: {lanes}.

For EACH lane, find operating restaurants with published menus of ANY type serving comparable dishes. Include different cuisines when the dishes fit. Return up to {count} distinct places, closest relevant options first.

For each, give the business name, full street address, official website if found (otherwise null), the occasion tag "direct" for every one, a one or two sentence reason that names the lane and the dishes they serve, and the source URLs you relied on.

Only include real, currently operating businesses you can support with search results. Exclude the subject itself, permanently closed businesses and caterers. If you are unsure whether a place is still open, leave it out."""
    return f"""You are researching local restaurant competition from a business standpoint. Use web search for current, verifiable public sources. Search the subject first, then its local market.

SUBJECT
{json.dumps(facts, ensure_ascii=False, separators=(",", ":"))}

TASK
Return the top {count} competitors to this restaurant: businesses competing for the same local customers, considering location, cuisine and dishes, price tier, service style and dining occasions. Order them from strongest competitor to weakest.

For each, give the business name, full street address, official website if found (otherwise null), one occasion tag ({occasions}), a one or two sentence reason, and the source URLs you relied on. Use "direct" for the same concept and customer; the other tags for competitors that win a specific occasion or pull customers from the same area.

Only include real, currently operating businesses you can support with search results. Exclude the subject itself, permanently closed businesses, caterers without a restaurant, wedding venues and anything outside the practical local market. If you are unsure whether a place is still open, leave it out."""


# ----- discovery -----

def _cached_set(subject, version=PROMPT_VERSION):
    filters = {"search_summary": _sweep_summary(subject)} if version == SWEEP_VERSION else {}
    return CompetitorSet.objects.filter(
        **filters, subject=subject, status=CompetitorSet.Status.RESOLVED, prompt_version=version, expires_at__gt=timezone.now(),
    ).first()


def _run_dish_discover(task):
    """Price runs: one web search per dish lane (see dish_search), merged into one candidate set. None = no menu to name dishes from."""
    from apps.market_data.services import dish_search

    run, subject = task.run, task.run.subject
    if not task.remote_job_id:
        if not dish_search.dish_groups(subject):
            return None
        cached = _cached_set(subject, dish_search.DISH_VERSION)
        if cached:
            run.competitor_set = cached
            run.save(update_fields=["competitor_set"])
            _queue_resolve(run)
            return Done(Status.CACHED, f"Reused dish-search competitor set from {cached.created_at:%b %d, %Y}.")
        task.remote_job_id = dish_search.submit_all(run, subject, DISCOVERY_SCHEMA)
        task.remote_started_at = timezone.now()
        task.save(update_fields=["remote_job_id", "remote_started_at"])
        return Wait(_setting("OPENAI_POLL_SECONDS"), f"Searching the web, dish by dish ({task.remote_job_id.count(',') + 1} searches).")
    finished, payloads, request_ids = dish_search.collect_all(task.remote_job_id, DISCOVERY_SCHEMA)
    if not finished:
        waited = (timezone.now() - task.remote_started_at).total_seconds() if task.remote_started_at else 0
        if waited > _setting("OPENAI_MAX_WAIT_SECONDS"):
            _clear_remote(task)
            raise ProviderError("Dish searches did not finish in time.", provider="openai", retryable=True)
        return Wait(_setting("OPENAI_POLL_SECONDS"), f"Searching the web, dish by dish ({int(waited)}s).")
    tally = CostTally()
    for record in AIRequest.objects.filter(request_id__in=request_ids):
        tally.add(record.estimated_cost_usd)
    tally.apply(task)
    if not payloads:
        _clear_remote(task)
        raise StopTask("The dish searches returned no usable answers.")
    first = AIRequest.objects.filter(request_id=request_ids[0]).first()
    competitor_set = save_competitor_set(subject, dish_search.merge(payloads), {"provider": first.provider, "model": first.model}, first, dish_search.DISH_VERSION)
    run.competitor_set = competitor_set
    run.save(update_fields=["competitor_set"])
    _queue_resolve(run)
    return Done(Status.SUCCEEDED, f"Found {competitor_set.entries.count()} candidates from {len(payloads)} dish searches.")


def run_discover(task):
    run, subject = task.run, task.run.subject
    by_menu = run.kind == run.Kind.PRICE
    version = MENU_PROMPT_VERSION if by_menu else PROMPT_VERSION
    if by_menu and not task.remote_job_id:
        # On first use the crawl may still be creating the menu task.
        if run.tasks.filter(venue=subject, kind__in=[Kind.CRAWL, Kind.MENU, Kind.DETAILS],
                            status__in=[Status.QUEUED, Status.RUNNING, Status.WAITING]).exists():
            return Wait(10, "Reading the restaurant menu before finding competitors.")
        _sweep_first(run, subject, task)
    if by_menu and not _setting("PRICE_CHECK_AI_SEARCH") and not _setting("PRICE_CHECK_DISH_SEARCH"):
        sweep = _cached_set(subject, sweep_version())  # Google alone found the rivals; no AI search unless PRICE_CHECK_AI_SEARCH is on
        run.competitor_set = sweep
        run.save(update_fields=["competitor_set"])
        _queue_resolve(run)
        return Done(Status.SUCCEEDED, f"Google found {sweep.entries.count() if sweep else 0} places; no AI search.")
    if by_menu and _setting("PRICE_CHECK_DISH_SEARCH") and (not task.remote_job_id or task.remote_job_id.startswith("dish:")):
        outcome = _run_dish_discover(task)
        if outcome is not None:
            return outcome
    if not task.remote_job_id:  # force_refresh re-crawls websites and re-extracts menus only; saved data here is reused while fresh
        cached = _cached_set(subject, version)
        if cached:
            run.competitor_set = cached
            run.save(update_fields=["competitor_set"])
            _queue_resolve(run)
            return Done(Status.CACHED, f"Reused competitor set from {cached.created_at:%b %d, %Y}.")
    gateway = AIGateway()
    if not task.remote_job_id:
        started = gateway.submit_background(
            discovery_prompt(subject, _setting("PRICE_CHECK_CANDIDATES" if by_menu else "DISCOVERY_CANDIDATES"), by_menu), task_category="structured",
            response_schema=DISCOVERY_SCHEMA, max_output_tokens=max(_setting("DISCOVERY_MAX_OUTPUT_TOKENS"), 32000 if by_menu else 0),
            tools=[{"type": "web_search", "search_context_size": _setting("DISCOVERY_SEARCH_CONTEXT")}],
            strict=False,  # matches the tested experiment (web search + non-strict JSON); output is validated here
            organization=run.organization, restaurant=run.restaurant, user=run.initiated_by,
        )
        task.remote_job_id = f"{started['request_id']}|{started['response_id']}"
        task.remote_started_at = timezone.now()
        task.save(update_fields=["remote_job_id", "remote_started_at"])
        return Wait(_setting("OPENAI_POLL_SECONDS"), "Searching the web for competitors.")
    request_id, response_id = task.remote_job_id.split("|", 1)
    try:
        result = gateway.collect_background(request_id, response_id, response_schema=DISCOVERY_SCHEMA)
    except Exception:
        _clear_remote(task)  # a retry must start a new search, not re-read a failed one
        raise
    if result is None:
        waited = (timezone.now() - task.remote_started_at).total_seconds() if task.remote_started_at else 0
        if waited > _setting("OPENAI_MAX_WAIT_SECONDS"):
            _clear_remote(task)
            raise ProviderError("Competitor search did not finish in time.", provider="openai", retryable=True)
        return Wait(_setting("OPENAI_POLL_SECONDS"), f"Searching the web for competitors ({int(waited)}s).")
    tally = CostTally()
    record = AIRequest.objects.filter(request_id=request_id).first()
    tally.add(record.estimated_cost_usd if record else None)
    tally.apply(task)
    payload = result.get("structured_output")
    if not isinstance(payload, dict):
        _clear_remote(task)
        raise StopTask("Competitor search returned output that was not valid JSON.")
    competitor_set = save_competitor_set(subject, payload, result, record, version)
    run.competitor_set = competitor_set
    run.save(update_fields=["competitor_set"])
    _queue_resolve(run)
    return Done(Status.SUCCEEDED, f"Found {competitor_set.entries.count()} candidates.")


def _clear_remote(task):
    task.remote_job_id, task.remote_started_at = "", None
    task.save(update_fields=["remote_job_id", "remote_started_at", "estimated_cost_usd", "cost_unknown"])


def save_competitor_set(subject, payload, result, ai_record, version=PROMPT_VERSION):
    competitor_set = CompetitorSet.objects.create(
        subject=subject, status=CompetitorSet.Status.DISCOVERED, provider=result.get("provider", ""),
        model=result.get("model", ""), prompt_version=version, search_summary=str(payload.get("search_summary", ""))[:4000],
        raw_response=payload, ai_request=ai_record,
        expires_at=timezone.now() + timedelta(days=_setting("COMPETITOR_SET_DAYS")),
    )
    seen = {normalized_name(subject.name)}
    rank = 0
    for candidate in payload.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        name = str(candidate.get("name") or "").strip()
        key = normalized_name(name)
        if not key or key in seen:
            continue
        seen.add(key)
        rank += 1
        occasion = candidate.get("occasion") if candidate.get("occasion") in OCCASIONS else CompetitorEntry.Occasion.DIRECT
        website = str(candidate.get("website_url") or "")
        CompetitorEntry.objects.create(
            competitor_set=competitor_set, rank=rank, ai_name=name[:200], ai_address=str(candidate.get("address") or "")[:300],
            ai_website=website[:500] if website.startswith(("http://", "https://")) else "", occasion=occasion,
            reason=str(candidate.get("reason") or "")[:2000],
            source_urls=[str(url)[:1000] for url in (candidate.get("source_urls") or []) if isinstance(url, str)][:10],
        )
    return competitor_set


def _queue_resolve(run):
    from apps.market_data.services.runner import add_task

    add_task(run, Kind.RESOLVE, priority=6)


# ----- resolution -----

def best_match(entry, places):
    wanted_name, wanted_address = normalized_name(entry.ai_name), normalized_name(entry.ai_address)
    scored = []
    for place in places:
        display = place.get("displayName") or {}
        name = normalized_name(display.get("text", "") if isinstance(display, dict) else str(display))
        address = normalized_name(place.get("formattedAddress", ""))
        name_score = SequenceMatcher(None, wanted_name, name).ratio() if wanted_name and name else 0
        address_score = SequenceMatcher(None, wanted_address, address).ratio() if wanted_address and address else 0
        score = name_score * 0.75 + address_score * 0.25
        if wanted_name and name and (wanted_name in name or name in wanted_name):
            score += 0.15
        scored.append((score, place))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if not scored or scored[0][0] < _setting("MATCH_THRESHOLD"):
        return None, scored[0][0] if scored else 0
    return scored[0][1], scored[0][0]


def _queue_competitor_lanes(run, venue, rank):
    from apps.market_data.services.runner import add_task

    if run.kind == run.Kind.PRICE and venue.pricegap_site_blocked:
        return  # Firecrawl refused this site twice; PriceGap does not spend on it again.
    if run.kind == run.Kind.PRICE and run.tasks.filter(kind=Kind.CRAWL, venue=venue).exists():
        return  # the Google sweep and the AI list can name the same place; read its menu once
    if needs_details(venue):
        # Details must precede a crawl when discovery used the lean mask and did not return a website.
        add_task(run, Kind.DETAILS, venue=venue, priority=10 + rank)
    add_task(run, Kind.CRAWL, venue=venue, priority=20 + rank)
    if run.kind == run.Kind.PRICE:  # a menu price check needs menus only: no reviews or search results
        return
    add_task(run, Kind.REVIEWS, venue=venue, priority=40 + rank)
    add_task(run, Kind.SEARCH, venue=venue, priority=60 + rank)


def _owner_choices(run):
    """Place IDs the owner always leaves out, and venues they always include (in the order they added them)."""
    from apps.market_data.models import CompetitorChoice

    choices = CompetitorChoice.objects.filter(restaurant=run.restaurant).select_related("venue").order_by("created_at")
    excluded = {c.venue.google_place_id for c in choices if c.choice == CompetitorChoice.Choice.EXCLUDE}
    included = [c.venue for c in choices if c.choice == CompetitorChoice.Choice.INCLUDE]
    return excluded, included


def _accept(run, venue, rank):
    """A competitor made the list. Owner-reviewed runs wait for confirmation before any per-competitor work."""
    if not run.owner_review:
        _queue_competitor_lanes(run, venue, rank)


def review_candidates(run):
    """The list an owner reviews: matched competitors in rank order, then their own additions, capped."""
    excluded, included = _owner_choices(run)
    seen, venues = {run.subject.google_place_id} | excluded, []
    if run.competitor_set_id:
        for entry in run.competitor_set.entries.filter(match_status=CompetitorEntry.MatchStatus.MATCHED).select_related("venue").order_by("rank"):
            if entry.venue and not entry.venue.pricegap_site_blocked and entry.venue.google_place_id not in seen and len(venues) < _setting("MAX_COMPETITORS"):
                seen.add(entry.venue.google_place_id)
                venues.append((entry.venue, entry))
    for venue in included:
        if not venue.pricegap_site_blocked and venue.google_place_id not in seen:
            seen.add(venue.google_place_id)
            venues.append((venue, None))
    return venues[:_setting("MAX_OWNER_COMPETITORS")]


SWEEP_MARK = "Google search:"


def sweep_tiles(subject):
    """Rectangles (south, west, north, east) that tile the area around the subject: a grid of PRICE_CHECK_TILES x PRICE_CHECK_TILES,
    PRICE_CHECK_TILE_SPAN_KM either side of it, the middle tile first. Text Search stops at about 60 places a query, so smaller areas find more."""
    n, half_km = max(1, _setting("PRICE_CHECK_TILES")), _setting("PRICE_CHECK_TILE_SPAN_KM")
    lat, lng = float(subject.latitude), float(subject.longitude)
    # Cells sit on a fixed world grid (not centred on the subject), so restaurants near each other get the same rectangles and can share cached searches.
    step_lat = (2 * half_km / n) / 111.0
    step_lng = (2 * half_km / n) / (111.0 * max(cos(radians(round(lat))), 0.2))  # width fixed per whole degree of latitude so neighbours agree
    row0, col0 = floor(lat / step_lat), floor(lng / step_lng)
    tiles = []
    for row in range(row0 - n // 2, row0 - n // 2 + n):
        for col in range(col0 - n // 2, col0 - n // 2 + n):
            south, west = round(row * step_lat, 5), round(col * step_lng, 5)
            box = (south, west, round(south + step_lat, 5), round(west + step_lng, 5))
            centre = ((south + step_lat / 2 - lat) ** 2 * 111 ** 2) + ((west + step_lng / 2 - lng) ** 2 * (111 * cos(radians(lat))) ** 2)
            tiles.append((centre, box))
    return [box for _, box in sorted(tiles)]


def _search_cell(query, tile, subject, max_distance, tally, requests_left, *, field_mask=None, pages=None, cache_namespace=""):
    """The places one query returns over one map cell, following next pages while they bring new places.
    Reads the shared `SearchCell` first (no Google request); otherwise searches and saves it, unless the request cap cut the walk short.
    Returns (places, requests_made)."""
    days = _setting("PRICE_CHECK_CELL_CACHE_DAYS")
    pages = pages or _setting("PRICE_CHECK_SWEEP_PAGES")
    area = ",".join(f"{v:.5f}" for v in tile) if tile else ""
    cache_query = f"{cache_namespace}:{query}"[:200] if cache_namespace else query[:200]
    if days and tile and (hit := SearchCell.objects.filter(query=cache_query, area=area, expires_at__gt=timezone.now()).first()):
        return hit.places, 0
    token, used, seen, collected, complete = "", 0, set(), [], False
    while used < pages:
        if used >= requests_left:
            break  # the run's request cap cut this walk short: use what we have, but do not save it as the full answer
        used += 1
        places, token, log = search_text_page(query, latitude=subject.latitude, longitude=subject.longitude, radius_meters=max_distance, rectangle=tile, page_token=token, max_results=20, field_mask=field_mask)
        tally.add_log(log)
        fresh = 0
        for place in places:
            if place.get("id") and place["id"] not in seen:
                seen.add(place["id"])
                collected.append(place)
                fresh += 1
        if not token or fresh < _setting("PRICE_CHECK_SWEEP_NEW_FOR_NEXT_PAGE"):
            complete = True  # a page that brought almost nothing new is not worth the next request
            break
    complete = complete or used >= pages
    if days and tile and complete:
        SearchCell.objects.update_or_create(query=cache_query, area=area, defaults={"places": collected, "requests_used": used, "expires_at": timezone.now() + timedelta(days=days)})
    return collected, used


def sweep_plan(subject):
    profile = price_discovery.groups(subject, DISH_LANES)
    queries = price_discovery.queries(subject, profile, _setting("PRICE_CHECK_SEARCHES"))
    return queries, sweep_tiles(subject) if subject.latitude is not None else []


def _sweep_summary(subject, strategy=None):
    queries, _ = sweep_plan(subject)
    strategy = strategy or sweep_strategy()
    if strategy == "staged":
        return f"Google search (staged {','.join(map(str, discovery_radii_miles()))} mi): " + json.dumps(queries, ensure_ascii=False)
    if strategy == "legacy":
        return "Google search: " + json.dumps(queries, ensure_ascii=False)
    return "Google search (adaptive): " + json.dumps(queries, ensure_ascii=False)


def _collect_staged_sweep(subject, queries, tally, requests_left, found):
    """Search the smallest radius first and expand only when the local market is sparse.

    Each radius has its own shared SearchCell namespace so a five-mile result is never
    mistaken for a ten- or twenty-mile result. Google results are de-duplicated by Place
    ID across every band.
    """
    query_limit = max(1, _setting("PRICE_CHECK_DISCOVERY_MAX_QUERIES"))
    pass_queries = queries[:query_limit]
    target = max(1, _setting("PRICE_CHECK_DISCOVERY_TARGET"))
    local_target = max(1, _setting("PRICE_CHECK_DISCOVERY_LOCAL_TARGET"))
    radii = discovery_radii_miles()
    last_radius = radii[-1]
    for radius_miles in radii:
        if requests_left <= 0:
            break
        radius_meters = int(radius_miles * 1609.344)
        for index, query in enumerate(pass_queries):
            if requests_left <= 0:
                break
            allowance = max(1, requests_left - (len(pass_queries) - index - 1))
            places, used = _search_cell(
                query, None, subject, radius_meters, tally, allowance,
                field_mask=settings.PLACES_TEXT_SEARCH_DISCOVERY_FIELDS,
                pages=1,
                cache_namespace=f"staged:{radius_miles}",
            )
            requests_left -= used
            for place in places:
                place_id = place.get("id")
                if not place_id or place_id == subject.google_place_id or place.get("businessStatus") != "OPERATIONAL":
                    continue
                location = place.get("location") or {}
                distance = distance_meters(subject.latitude, subject.longitude, location.get("latitude"), location.get("longitude"))
                if distance is not None and distance > radius_meters:
                    continue
                if place_id not in found:
                    found[place_id] = {"place": place, "queries": [], "distance": distance}
                if query not in found[place_id]["queries"]:
                    found[place_id]["queries"].append(query)
        threshold = local_target if radius_miles == radii[0] else target
        if len(found) >= threshold or radius_miles == last_radius:
            break
    return found, requests_left


def _collect_sweep_pass(subject, queries, tiles, max_distance, tally, requests_left, strategy, found):
    """Collect one discovery strategy pass, returning candidates and remaining request budget."""
    adaptive = strategy == "adaptive"
    query_limit = _setting("PRICE_CHECK_DISCOVERY_MAX_QUERIES") if adaptive else len(queries)
    pass_queries = queries[:max(1, query_limit)]
    field_mask = settings.PLACES_TEXT_SEARCH_DISCOVERY_FIELDS if adaptive else settings.PLACES_TEXT_SEARCH_FIELDS
    pages = 1 if adaptive else _setting("PRICE_CHECK_SWEEP_PAGES")
    cache_namespace = strategy if adaptive else ""
    target = _setting("PRICE_CHECK_DISCOVERY_TARGET") if adaptive else None
    if adaptive:
        # Spend the cheap first pass in the center, then add the remaining menu signals before moving outward.
        center, outer = (tiles or [None])[:1], (tiles or [None])[1:]
        remaining_queries = queries[len(pass_queries):]
        phases = [(center, pass_queries), (center, remaining_queries), (outer, pass_queries), (outer, remaining_queries)]
    else:
        phases = [(tiles or [None], pass_queries)]
    for phase_tiles, phase_queries in phases:
        for tile in phase_tiles:
            for index, query in enumerate(phase_queries):
                if requests_left <= 0:
                    return found, requests_left
                # Reserve a first page for every remaining query in this tile.
                allowance = max(1, requests_left - (len(phase_queries) - index - 1))
                places, used = _search_cell(
                    query, tile, subject, max_distance, tally, allowance,
                    field_mask=field_mask, pages=pages, cache_namespace=cache_namespace,
                )
                requests_left -= used
                for place in places:
                    place_id = place.get("id")
                    if not place_id or place_id == subject.google_place_id or place.get("businessStatus") != "OPERATIONAL":
                        continue
                    location = place.get("location") or {}
                    distance = distance_meters(subject.latitude, subject.longitude, location.get("latitude"), location.get("longitude"))
                    if distance is not None and distance > max_distance:
                        continue
                    if place_id not in found:
                        found[place_id] = {"place": place, "queries": [], "distance": distance}
                    if query not in found[place_id]["queries"]:
                        found[place_id]["queries"].append(query)
                if adaptive and len(found) >= target:
                    return found, requests_left
    return found, requests_left


def _sweep_first(run, subject, task, *, queue=True, force_refresh=False):
    """Search local food groups, starting at five miles and expanding only when sparse."""
    limit, max_distance = _setting("PRICE_CHECK_SWEEP_MAX"), pricegap_max_distance_meters()
    excluded, _ = _owner_choices(run)
    strategy = sweep_strategy()
    version = sweep_version(strategy)
    competitor_set = None if force_refresh else _cached_set(subject, version)
    tally = CostTally()
    if competitor_set is None:
        competitor_set = CompetitorSet.objects.create(
            subject=subject, status=CompetitorSet.Status.DISCOVERED, provider="google_places", prompt_version=version,
            search_summary=_sweep_summary(subject, strategy), expires_at=timezone.now() + timedelta(days=_setting("COMPETITOR_SET_DAYS")))
        queries, tiles = sweep_plan(subject)
        found, requests_left = {}, _setting("PRICE_CHECK_SWEEP_REQUESTS")
        strategy_used = strategy
        fallback_reason = ""
        try:
            if strategy == "staged":
                found, requests_left = _collect_staged_sweep(subject, queries, tally, requests_left, found)
            else:
                found, requests_left = _collect_sweep_pass(subject, queries, tiles, max_distance, tally, requests_left, strategy, found)
            if strategy == "adaptive" and len(found) < _setting("PRICE_CHECK_DISCOVERY_FALLBACK_MIN"):
                fallback_reason = f"adaptive found {len(found)} usable candidates"
                found = {}
                found, requests_left = _collect_sweep_pass(subject, queries, tiles, max_distance, tally, requests_left, "legacy", found)
                strategy_used = "legacy_fallback"
        finally:
            tally.apply(task)
            radius_note = f" across {','.join(map(str, discovery_radii_miles()))} mi" if strategy == "staged" else ""
            task.detail = f"Discovery {strategy_used}{radius_note}: {(_setting('PRICE_CHECK_SWEEP_REQUESTS') - requests_left)} requests, {len(found)} candidates"
            if fallback_reason:
                task.detail += f"; fallback: {fallback_reason}"
            task.save(update_fields=["estimated_cost_usd", "cost_unknown", "detail"])
        ranked = sorted(found.values(), key=lambda item: price_discovery.rank(item, _setting("PRICE_CHECK_LOCAL_MILES")))
        for rank, item in enumerate(ranked[: _setting("PRICE_CHECK_SWEEP_KEEP")], start=1):
            venue = upsert_from_search(item["place"])
            CompetitorEntry.objects.create(
                competitor_set=competitor_set, rank=rank, ai_name=venue.name[:200], ai_address=(item["place"].get("formattedAddress") or "")[:300], ai_website=(venue.website or "")[:500],
                occasion=CompetitorEntry.Occasion.DIRECT, reason=f"{SWEEP_MARK} {', '.join(item['queries'][:4])}", match_status=CompetitorEntry.MatchStatus.MATCHED, venue=venue,
                distance_meters=int(item["distance"]) if item["distance"] is not None else None)
        competitor_set.status, competitor_set.resolved_at = CompetitorSet.Status.RESOLVED, timezone.now()
        competitor_set.save(update_fields=["status", "resolved_at"])
        run.competitor_set = competitor_set
        run.save(update_fields=["competitor_set"])
    if not queue:
        return competitor_set.entries.filter(match_status=CompetitorEntry.MatchStatus.MATCHED).count()
    queued = 0
    for entry in competitor_set.entries.filter(match_status=CompetitorEntry.MatchStatus.MATCHED).select_related("venue").order_by("rank"):
        if entry.venue.google_place_id not in excluded and queued < limit:
            _queue_competitor_lanes(run, entry.venue, entry.rank)
            queued += 1
    return queued


def run_resolve(task):
    run = task.run
    competitor_set = run.competitor_set
    if competitor_set is None:
        return Done(Status.SKIPPED, "No competitor set to resolve.")
    subject = run.subject
    limit = _setting("PRICE_CHECK_MAX_COMPETITORS" if run.kind == run.Kind.PRICE else "MAX_COMPETITORS")
    max_distance = pricegap_max_distance_meters() if run.kind == run.Kind.PRICE else _setting("MAX_DISTANCE_METERS")
    tally = CostTally()
    excluded, included = _owner_choices(run)
    accepted_place_ids = set()
    accepted = 0
    try:
        for entry in competitor_set.entries.order_by("rank"):
            if entry.match_status == CompetitorEntry.MatchStatus.MATCHED and entry.venue_id:
                place_id = entry.venue.google_place_id
                if accepted < limit and place_id not in accepted_place_ids and place_id not in excluded:
                    accepted += 1
                    accepted_place_ids.add(place_id)
                    _accept(run, entry.venue, entry.rank)
                continue
            if entry.match_status not in (CompetitorEntry.MatchStatus.PENDING, CompetitorEntry.MatchStatus.ERROR):
                continue
            if accepted >= limit:
                entry.match_status = CompetitorEntry.MatchStatus.NOT_NEEDED
                entry.save(update_fields=["match_status"])
                continue
            query = ", ".join(part for part in (entry.ai_name, entry.ai_address) if part)
            places, log = search_text_near(query, latitude=subject.latitude, longitude=subject.longitude, radius_meters=max_distance, max_results=5)
            tally.add_log(log)
            match, score = best_match(entry, places)
            entry.match_score = round(score, 3) if score else None
            if match is None:
                entry.match_status, entry.match_note = CompetitorEntry.MatchStatus.NO_MATCH, "No sufficiently similar Google place."
            elif match.get("id") == subject.google_place_id:
                entry.match_status = CompetitorEntry.MatchStatus.IS_SUBJECT
            elif match.get("businessStatus") != "OPERATIONAL":
                entry.match_status, entry.match_note = CompetitorEntry.MatchStatus.CLOSED, f"Google status: {match.get('businessStatus') or 'unknown'}"
            elif match.get("id") in accepted_place_ids:
                entry.match_status = CompetitorEntry.MatchStatus.DUPLICATE
            else:
                location = match.get("location") or {}
                distance = distance_meters(subject.latitude, subject.longitude, location.get("latitude"), location.get("longitude"))
                entry.distance_meters = distance
                if distance is not None and distance > max_distance:
                    entry.match_status, entry.match_note = CompetitorEntry.MatchStatus.TOO_FAR, f"{distance / 1000:.1f} km away"
                else:
                    venue = upsert_from_search(match)
                    if not venue.website and entry.ai_website:
                        venue.website = entry.ai_website  # cited by the discovery search; Places listed none
                        venue.save(update_fields=["website", "updated_at"])
                    entry.venue, entry.match_status = venue, CompetitorEntry.MatchStatus.MATCHED
                    if venue.google_place_id in excluded:
                        entry.match_note = "Left out by the owner."
                    else:
                        accepted += 1
                        accepted_place_ids.add(venue.google_place_id)
                        _accept(run, venue, entry.rank)
            entry.save()
    finally:
        tally.apply(task)
        task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    competitor_set.status, competitor_set.resolved_at = CompetitorSet.Status.RESOLVED, timezone.now()
    competitor_set.save(update_fields=["status", "resolved_at"])
    total = competitor_set.entries.count()
    added = 0
    for venue in included:  # the owner's own additions always make the list, up to the overall cap
        owner_cap = 1000 if run.kind == run.Kind.PRICE else _setting("MAX_OWNER_COMPETITORS")  # a price check always keeps the places staff added by name
        if venue.google_place_id in accepted_place_ids or (accepted + added >= owner_cap):
            continue
        accepted_place_ids.add(venue.google_place_id)
        added += 1
        _accept(run, venue, 100 + added)
    if run.owner_review:
        from apps.market_data.services.runner import notify_list_ready

        notify_list_ready(run)
        return Done(Status.SUCCEEDED, f"Found {accepted + added} competitors for the owner to review.")
    if accepted + added == 0:
        raise StopTask(f"None of the {total} candidates matched an operating Google place.")
    return Done(Status.SUCCEEDED, f"Kept {accepted} of {total} candidates." + (f" Added {added} chosen by the owner." if added else ""))


# ----- place details -----

def run_details(task):
    venue = task.venue
    if not needs_details(venue):
        return Done(Status.CACHED, "Place Details still fresh.")
    fields = settings.PLACES_PRICE_CHECK_DETAILS_FIELDS if task.run.kind == task.run.Kind.PRICE else settings.PLACES_DETAILS_FIELDS
    normalized, raw, fields, log = fetch_place_details(venue.google_place_id, fields=fields)
    tally = CostTally()
    tally.add_log(log)
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    apply_details(venue, normalized, raw, fields)
    return Done(Status.SUCCEEDED, f"Status {venue.business_status or 'unknown'}.")
