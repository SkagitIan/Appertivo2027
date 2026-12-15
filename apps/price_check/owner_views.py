"""Signed-in owner pages for the "Am I priced right?" tool (`/app/price-check/`). Org-scoped through the owner's own restaurant."""
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.onboarding import PLACE_ID_PATTERN
from apps.workspace.services import primary_restaurant

from . import owner


def _restaurant(request):
    return primary_restaurant(request.user)


@owner_app
def page(request):
    restaurant = _restaurant(request)
    if restaurant is None:
        return redirect("onboarding")
    context = owner.report(restaurant)
    return render(request, "workspace/price_check/page.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "has_venue": restaurant.venue is not None, "cap": owner._setting("PRICE_CHECK_MAX_OWNER_PLACES", 10),
        "max_mb": owner.uploads.limit("MAX_BYTES") // (1024 * 1024), "max_files": owner.uploads.limit("MAX_FILES"), **context, **nav_context("pricecheck")})


@owner_app
@require_POST
@rate_limit("price_check_start", 6, 3600)
def start(request):
    restaurant = _restaurant(request)
    try:
        owner.start_check(restaurant, request.user)
        messages.success(request, "Checking your prices. This takes a few minutes; you can leave this page open.")
    except owner.Refused as refusal:
        messages.error(request, str(refusal))
    return redirect("app-pricecheck")


@owner_app
@require_GET
@never_cache
def status(request):
    restaurant = _restaurant(request)
    report = owner.report(restaurant)
    return JsonResponse({"signature": report["signature"], "working": report["working"], "pct": (report["progress"] or {}).get("pct", 0)})


@owner_app
@require_POST
@rate_limit("price_check_add", 20, 3600)
def add(request):
    restaurant = _restaurant(request)
    place_id = request.POST.get("place_id", "")
    suggestion = request.session.get("places_suggestions", {}).get(place_id)  # only places this visitor was shown
    if not PLACE_ID_PATTERN.match(place_id) or not suggestion:
        messages.error(request, "Search for the restaurant again, then pick it from the list.")
    else:
        try:
            venue = owner.add_place(restaurant, request.user, place_id, suggestion["name"], suggestion["address"])
            messages.success(request, f"Added {venue.name}. We're finding its menu now and will add it to your comparison.")
        except owner.Refused as refusal:
            messages.error(request, str(refusal))
        except ValueError as error:
            messages.error(request, str(error))
    return redirect(reverse("app-pricecheck") + "#add")


@owner_app
@require_POST
@rate_limit("menu_upload", 12, 3600)
def menu(request, venue_id):
    restaurant = _restaurant(request)
    try:
        saved = owner.save_place_menu(restaurant, request.user, venue_id, request.FILES.getlist("menu_files"), request.POST.get("menu_text", ""))
        messages.success(request, f"Got it: reading {saved} item(s). It will be added to your comparison when it's ready.")
    except owner.Refused as refusal:
        messages.error(request, str(refusal))
    return redirect(reverse("app-pricecheck") + "#add")
