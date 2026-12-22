"""Onboarding: find the restaurant, confirm it, load its foundation data, choose tools.

Provider calls stay in apps.integrations.services.places; these views only parse requests,
check permissions, and shape responses.
"""
import json

from django.conf import settings
import logging
import re
import uuid

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.integrations.services.policies import DataPolicyBlocked
from apps.integrations.services.places import GooglePlacesService, IntegrationNotConfigured
from apps.prospects.flow import confirm_session_prospect, forget_session_prospect, session_prospect

from .forms import ManualRestaurantForm
from .services import (
    RestaurantAlreadyClaimed, claim_google_place, link_google_place, create_owner_restaurant, foundation_status, google_identity,
    is_staff_preview, load_foundation, places_attribution, primary_restaurant, save_tool_selections, tool_statuses,
)
from .tool_catalog import FREE_KEYS, FULL_TOOLKIT, PAID_KEYS, TOOLS, TOOLS_BY_KEY

logger = logging.getLogger(__name__)

PLACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{10,255}$")
MAX_REMEMBERED_SUGGESTIONS = 60
SEARCH_UNAVAILABLE = "Search isn't available right now. You can enter your restaurant manually."


def _session_token(request):
    return request.session.setdefault("places_session_token", str(uuid.uuid4()))


def _clear_search_session(request):
    for key in ("places_session_token", "places_suggestions"):
        request.session.pop(key, None)


def _tool_picker_context(request, restaurant):
    prefilled = request.session.get("interest_tool", "")
    prefilled_keys = set(PAID_KEYS) if prefilled == FULL_TOOLKIT["key"] else ({prefilled} if prefilled in PAID_KEYS else set())
    selected = {key for key, status in tool_statuses(restaurant.organization).items() if status == "selected"} if restaurant else set()
    return {
        "free_tools": [TOOLS_BY_KEY[key] for key in FREE_KEYS],
        "paid_tools": [{**TOOLS_BY_KEY[key], "checked": key in prefilled_keys or key in selected} for key in PAID_KEYS],
        "bundle": FULL_TOOLKIT,
        "bundle_checked": set(PAID_KEYS) <= (prefilled_keys | selected),
        "prefilled": prefilled in PAID_KEYS or prefilled == FULL_TOOLKIT["key"],
    }


@login_required
def page(request):
    restaurant = primary_restaurant(request.user)
    prospect = session_prospect(request) if restaurant is None else None
    wants_tools = request.GET.get("step") == "tools"
    # A restaurant entered by hand has no Google place, so nothing can be compared yet: "?relink=1" lets them find it on Google now.
    relink = bool(restaurant and request.GET.get("relink") and google_identity(restaurant) is None)
    if restaurant and not wants_tools and not relink:
        return redirect("app-overview")
    status = foundation_status(restaurant) if restaurant else None
    context = {
        "step": "find" if (relink or not restaurant) else "tools",
        "restaurant": restaurant,
        "prospect": prospect,
        "session_token": _session_token(request) if (relink or not restaurant) else "",
        "attribution": places_attribution(),
        "manual_form": ManualRestaurantForm(),
        "relink": relink,
        "single_product": settings.STAFF_ONLY_TOOLS and not request.user.is_staff,
        "autoload_foundation": bool(restaurant and status and status["state"] in ("pending", "stale")),
        **_tool_picker_context(request, restaurant),
    }
    return render(request, "workspace/onboarding.html", context)


@login_required
@require_GET
@never_cache
def autocomplete(request):
    if is_staff_preview(request):
        return JsonResponse({"error": "Prospect previews are read-only."}, status=403)
    query = request.GET.get("q", "").strip()
    attribution = places_attribution()
    if len(query) < 3:
        return JsonResponse({"results": [], "attribution": attribution})
    try:
        suggestions = GooglePlacesService().autocomplete(query, session_token=_session_token(request))
    except (IntegrationNotConfigured, DataPolicyBlocked, requests.RequestException, ValueError) as error:
        # The owner sees a generic message; the reason goes to the server log (no key or query text in it).
        logger.warning("Places autocomplete unavailable: %s: %s", type(error).__name__, str(error)[:300])
        return JsonResponse({"error": SEARCH_UNAVAILABLE}, status=503)
    remembered = request.session.setdefault("places_suggestions", {})
    results = []
    for suggestion in suggestions:
        prediction = suggestion.get("placePrediction") or {}
        place_id = prediction.get("placeId", "")
        if not PLACE_ID_PATTERN.match(place_id):
            continue
        structured = prediction.get("structuredFormat") or {}
        name = (structured.get("mainText") or {}).get("text") or (prediction.get("text") or {}).get("text", "")
        address = (structured.get("secondaryText") or {}).get("text", "")
        remembered[place_id] = {"name": name[:200], "address": address[:300]}
        results.append({"place_id": place_id, "name": name[:200], "address": address[:300]})
    while len(remembered) > MAX_REMEMBERED_SUGGESTIONS:
        remembered.pop(next(iter(remembered)))
    request.session.modified = True
    return JsonResponse({"results": results, "attribution": attribution})


def _json_body(request):
    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@login_required
@require_POST
def confirm(request):
    if is_staff_preview(request):
        return JsonResponse({"ok": False, "error": "Prospect previews are read-only."}, status=403)
    existing = primary_restaurant(request.user)
    place_id = str(_json_body(request).get("place_id", ""))
    if existing and google_identity(existing) is not None:
        confirm_session_prospect(request, place_id)
        return JsonResponse({"ok": True, "restaurant": existing.name})
    # Only places this visitor was actually shown can be claimed.
    suggestion = request.session.get("places_suggestions", {}).get(place_id)
    if not suggestion:
        return JsonResponse({"ok": False, "error": "Please search for your restaurant again."}, status=400)
    try:
        if existing:  # entered by hand earlier: link the Google place they just picked to it
            link_google_place(existing, place_id)
            confirm_session_prospect(request, place_id)
            return JsonResponse({"ok": True, "restaurant": existing.name, "address": suggestion["address"]})
        restaurant = claim_google_place(request.user, place_id, suggestion["name"] or "My restaurant")
    except RestaurantAlreadyClaimed:
        return JsonResponse({
            "ok": False,
            "error": "This restaurant is already linked to another Appertivo account. If that's a mistake, please contact the Appertivo team.",
        }, status=409)
    confirm_session_prospect(request, place_id)
    return JsonResponse({"ok": True, "restaurant": restaurant.name, "address": suggestion["address"]})


def _queue_local_research(restaurant, user):
    """Start the background regional profile every tool reuses. Best effort: never blocks onboarding."""
    from apps.market_data.services.runner import start_menu_prep, start_region_research

    try:
        start_region_research(restaurant, user=user)
    except Exception as error:  # logged for staff; the owner carries on
        from apps.activity.errors import report_error

        report_error(error, "onboarding.start_region_research", restaurant=restaurant.pk)
    try:
        start_menu_prep(restaurant, user=user)  # reads the restaurant's own website menu so Delivery and Specials start prefilled
    except Exception as error:
        from apps.activity.errors import report_error

        report_error(error, "onboarding.start_menu_prep", restaurant=restaurant.pk)


@login_required
@require_POST
def foundation(request):
    if is_staff_preview(request):
        return JsonResponse({"ok": False, "error": "Prospect previews are read-only."}, status=403)
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return JsonResponse({"ok": False, "error": "Confirm your restaurant first."}, status=400)
    ok, message = load_foundation(restaurant, session_token=request.session.get("places_session_token"))
    if ok:
        _clear_search_session(request)
        from apps.price_check.owner import can_use

        can_scan = can_use(restaurant, request.user)
        # A direct PriceGap scan already collects the subject menu.
        if not (can_scan and request.content_type == "application/json" and _json_body(request).get("direct_scan") and settings.STAFF_ONLY_TOOLS and not request.user.is_staff):
            _queue_local_research(restaurant, request.user)
        return JsonResponse({"ok": True, "message": message, "can_scan": can_scan})
    return JsonResponse({"ok": False, "error": message}, status=502)


@login_required
@require_POST
def manual(request):
    if is_staff_preview(request):
        messages.info(request, "Prospect previews are read-only. Exit preview mode to make changes.")
        return redirect("app-overview")
    if primary_restaurant(request.user):
        return redirect("app-overview")
    form = ManualRestaurantForm(request.POST)
    if not form.is_valid():
        return render(request, "workspace/onboarding.html", {
            "step": "find", "restaurant": None, "session_token": _session_token(request), "attribution": places_attribution(),
            "single_product": settings.STAFF_ONLY_TOOLS and not request.user.is_staff,
            "manual_form": form, "show_manual": True, "autoload_foundation": False, **_tool_picker_context(request, None),
        })
    data = form.cleaned_data
    create_owner_restaurant(request.user, data["name"], address=data["address"], city=data["city"], region=data["region"])
    _clear_search_session(request)
    forget_session_prospect(request)
    return redirect(f"{request.path.rsplit('manual/', 1)[0]}?step=tools")


@login_required
@require_POST
def tools(request):
    if is_staff_preview(request):
        messages.info(request, "Prospect previews are read-only. Exit preview mode to make changes.")
        return redirect("app-overview")
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    skipped = bool(request.POST.get("skip"))
    requested = [] if skipped else request.POST.getlist("tools") + (["full_toolkit"] if request.POST.get("bundle") else [])
    result = save_tool_selections(restaurant.organization, requested,
                                  prefilled_key=request.session.pop("interest_tool", None))
    if settings.STAFF_ONLY_TOOLS and not request.user.is_staff:  # PriceGap is the one owner product: no tool picking
        return redirect("app-pricecheck")
    messages.success(request, result.message)
    if "competitive" in result.tool_keys:  # bought it: go straight to the page and watch it start
        from .competitive import start_owner_analysis

        _, problem = start_owner_analysis(request.user, restaurant)
        if problem:
            messages.info(request, problem)
        return redirect("app-competitive")
    return redirect("app-overview")
