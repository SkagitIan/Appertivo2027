"""Find rivals dish by dish: one web-search call per dish lane, naming the subject's real menu items.

Used by the menu price check. Each lane ("prime rib", "burgers"...) becomes one focused search, so a pub with a good burger
or an Italian place with a pasta dish is found because of the dish, not because of its cuisine.
"""
import json

from django.conf import settings

from apps.ai_engine.models import AIRequest, AIResponse
from apps.ai_engine.services.gateway import AIGateway
from apps.market_data.models import ExtractedMenu

DISH_VERSION = 105


def _setting(name):
    return settings.MARKET_DATA[name]


def dish_groups(subject):
    """[(lane label, [dish names from the subject's stored menu])], at most PRICE_CHECK_DISH_SEARCHES. No calls."""
    from apps.market_data.services.competitors import DISH_LANES

    menu = ExtractedMenu.current_for(subject, usable_only=True)
    if menu is None:
        return []
    names = list(dict.fromkeys(menu.items.values_list("name", flat=True)))
    groups = []
    for words, label, _query in DISH_LANES:
        found = [n for n in names if any(w in n.lower() for w in words)][:4]
        if found:
            groups.append((label, found))
    return groups[: _setting("PRICE_CHECK_DISH_SEARCHES")]


def dish_prompt(subject, label, dishes, count):
    places = subject.places_normalized or {}
    facts = {"name": subject.name, "address": subject.address, "primary_type": subject.primary_type, "types": places.get("types", [])}
    listed = "; ".join(dishes)
    return f"""You are finding restaurants whose menus a diner would compare against one restaurant's {label}. Use web search for current, verifiable public sources.

SUBJECT
{json.dumps(facts, ensure_ascii=False, separators=(",", ":"))}

The subject serves these dishes: {listed}.

TASK
Search about 50 miles around the subject, in every nearby town and city, for operating restaurants that serve the same kind of dish ({label}) and publish their menu online. Look for the dish itself on menus (for example "{dishes[0]}" or similar), not for the subject's cuisine. Pubs, taverns, family restaurants, Italian places, steakhouses, seafood houses, resorts and casinos all count when the dish is on their menu. Skip fast food chains and places with no menu online. Return up to {count} places.

For each, give the business name, full street address, official website if found (otherwise null), the occasion tag "direct" for every one, a one or two sentence reason naming the dish they serve, and the source URLs you relied on.

Only include real, currently operating businesses you can support with search results. Exclude the subject itself and permanently closed businesses. If you are unsure a place is still open, leave it out."""


def submit_all(run, subject, schema):
    """Start one background search per lane. Returns the job ids as 'request|response,...' (one per lane)."""
    gateway, ids = AIGateway(), []
    for label, dishes in dish_groups(subject):
        started = gateway.submit_background(
            dish_prompt(subject, label, dishes, _setting("PRICE_CHECK_DISH_PER_SEARCH")), task_category="structured",
            response_schema=schema, max_output_tokens=16000,
            tools=[{"type": "web_search", "search_context_size": _setting("DISCOVERY_SEARCH_CONTEXT")}], strict=False,
            organization=run.organization, restaurant=run.restaurant, user=run.initiated_by,
        )
        ids.append(f"{started['request_id']}|{started['response_id']}")
    return "dish:" + ",".join(ids)


def collect_all(job_ids, schema):
    """(finished, payloads, request ids). Searches already collected are read back from the database, never collected twice.
    A search that failed is skipped (the other lanes still count)."""
    gateway, payloads, request_ids, finished = AIGateway(), [], [], True
    for pair in job_ids.removeprefix("dish:").split(","):
        request_id, response_id = pair.split("|", 1)
        request_ids.append(request_id)
        record = AIRequest.objects.get(request_id=request_id)
        if record.status == AIRequest.Status.SUCCEEDED:
            response = AIResponse.objects.filter(request=record).first()
            if response and isinstance(response.structured_output, dict):
                payloads.append(response.structured_output)
            continue
        if record.status == AIRequest.Status.FAILED:
            continue
        try:
            result = gateway.collect_background(request_id, response_id, response_schema=schema)
        except Exception:
            continue  # the gateway marked it failed; the other lanes still count
        if result is None:
            finished = False
        elif isinstance(result.get("structured_output"), dict):
            payloads.append(result["structured_output"])
    return finished, payloads, request_ids


def merge(payloads):
    """One payload: candidates from every lane, a place named twice kept once (the first reason stays)."""
    from apps.market_data.services.competitors import normalized_name

    seen, candidates = set(), []
    for payload in payloads:
        for candidate in payload.get("candidates") or []:
            key = normalized_name(str(candidate.get("name") or "")) if isinstance(candidate, dict) else ""
            if key and key not in seen:
                seen.add(key)
                candidates.append(candidate)
    return {"search_summary": f"{len(payloads)} dish searches", "candidates": candidates}
