"""Signed-in owner pages for the "Am I priced right?" tool (`/app/price-check/`). Org-scoped through the owner's own restaurant."""
from django.contrib import messages
from django.http import Http404, JsonResponse
from decimal import Decimal, InvalidOperation

from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.onboarding import PLACE_ID_PATTERN
from apps.workspace import subscription
from apps.workspace.services import primary_restaurant
from apps.prospects.flow import record_first_report

from . import dish_find, owner, presentation, signals
from .models import DishQuery


def _restaurant(request):
    return primary_restaurant(request.user)


@owner_app
def page(request):
    restaurant = _restaurant(request)
    if restaurant is None:
        return redirect("onboarding")
    record_first_report(request)
    setup = owner.setup_state(restaurant)
    context = owner.report(restaurant, request.user)
    signals.prepare(request.user, restaurant, context)
    return render(request, "workspace/price_check/page.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "plans": subscription.plans(), "has_venue": restaurant.venue is not None, "setup": setup, "cap": owner._setting("PRICE_CHECK_MAX_OWNER_PLACES", 10),
        "max_mb": owner.uploads.limit("MAX_BYTES") // (1024 * 1024), "max_files": owner.uploads.limit("MAX_FILES"), "dynamic_detail": True, **context, **nav_context("pricecheck", request.user)})


@owner_app
def watchlist(request):
    restaurant = _restaurant(request)
    if restaurant is None:
        return redirect("onboarding")
    context = owner.report(restaurant, request.user)
    context["rows"] = [row for row in context["rows"] if row["watched"]]
    context.update(presentation.view_sets(context["rows"]))
    context["has_results"] = bool(context["rows"])
    context["watchlist_only"] = True
    return render(request, "workspace/price_check/watchlist.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "has_venue": restaurant.venue is not None,
        "watchlist_only": True, **context, **nav_context("watchlist", request.user)})


@owner_app
@require_GET
@never_cache
def detail(request, item_key):
    """Return one org-scoped detail drawer body for a stored owner comparison."""
    restaurant = _restaurant(request)
    context = owner.report(restaurant, request.user)
    row = next((candidate for candidate in context["rows"] if candidate.get("key") == item_key), None)
    if row is None:
        raise Http404
    signals.prepare(request.user, restaurant, context)
    return render(request, "workspace/price_check/_detail.html", {"row": row, "restaurant_name": restaurant.name})


@owner_app
@require_POST
def watch(request):
    restaurant = _restaurant(request)
    try:
        watched, count = owner.toggle_watch(restaurant, request.POST.get("dish", ""))
    except owner.Refused as refusal:
        return JsonResponse({"error": str(refusal)}, status=400)
    return JsonResponse({"watched": watched, "count": count})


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
@require_POST
@rate_limit("price_check_share", 3, 3600)
def share_preview(request):
    restaurant = _restaurant(request)
    try:
        from apps.prospects.build import build_pricegap_preview

        build_pricegap_preview(restaurant)
        messages.success(request, "Your shareable preview is ready below. No email was sent.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("app-pricecheck")


@owner_app
@require_GET
@never_cache
def status(request):
    restaurant = _restaurant(request)
    return JsonResponse(owner.light_status(restaurant))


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


def _dish_payload(request, record):
    """JSON for the new-menu-item dialog: its status and, when finished, the rendered answer. Prices and the median come from stored menus."""
    if record.status == "failed":
        return {"id": record.pk, "status": "failed", "html": "", "error": "We couldn't finish that search. Try again in a few minutes."}
    if record.status != "complete":
        return {"id": record.pk, "status": record.status, "html": ""}
    try:
        price = Decimal(request.GET.get("price", "").replace("$", "").strip() or "x")
        price = price if 0 < price < 10000 else None
    except InvalidOperation:
        price = None
    data = dish_find.result(record.restaurant, record.answer, price, exclude=record.removed)
    return {"id": record.pk, "status": "complete", "html": render_to_string("workspace/price_check/_dish_result.html", {"data": data, "query": record.text, "record": record, "max_miles": dish_find.max_miles()}, request=request)}


@owner_app
@require_POST
@rate_limit("price_dish_start", 20, 3600)
def dish_start(request):
    restaurant = _restaurant(request)
    if restaurant is None or restaurant.venue is None:
        return JsonResponse({"error": "Finish setting up your restaurant first."}, status=400)
    if not owner.can_use(restaurant, request.user):
        return JsonResponse({"error": owner.NO_ACCESS}, status=402)
    record, reason = dish_find.start(restaurant, request.POST.get("query", ""), request.POST.get("notes", ""), user=request.user)
    if record is None:
        return JsonResponse({"error": reason}, status=400)
    return JsonResponse(_dish_payload(request, record))


@owner_app
@require_GET
@never_cache
def dish_status(request, query_id):
    record = get_object_or_404(DishQuery, pk=query_id, restaurant=_restaurant(request))
    return JsonResponse(_dish_payload(request, record))


@owner_app
@require_POST
def dish_remove(request, query_id):
    record = get_object_or_404(DishQuery, pk=query_id, restaurant=_restaurant(request))
    dish_find.remove_row(record, request.POST.get("row", ""))
    return JsonResponse(_dish_payload(request, record))


@owner_app
@require_POST
@rate_limit("price_check_review", 180, 3600)
def review_pair(request, match_id):
    from .review import decide

    restaurant = _restaurant(request)
    action = request.POST.get("action")
    if not restaurant or not owner.can_use(restaurant, request.user):
        messages.error(request, owner.NO_ACCESS)
    elif action not in ("approve", "undo") or not decide(
        restaurant, match_id, request.POST.get("owner"), request.POST.get("row"), action == "approve"
    ):
        messages.error(request, "This comparison has changed. Review the latest prices.")
    else:
        messages.success(request, "Prices updated.")
    return redirect(reverse("app-pricecheck") + "?review=1#possible")


@owner_app
@require_POST
@rate_limit("price_check_rematch", 6, 3600)
def rematch(request):
    from . import llm_match, services

    restaurant = _restaurant(request)
    if restaurant is None or not restaurant.venue_id:
        return redirect("onboarding")
    if not owner.can_use(restaurant, request.user):
        messages.error(request, owner.NO_ACCESS)
    elif services.runner.active_price_run(restaurant):
        messages.info(request, "A price check is already running.")
    elif not restaurant.price_matches.filter(status__in=["complete", "failed"]).exists():
        messages.info(request, "Run a price check first.")
    elif not any(tag.startswith("S.") and item.price_min for tag, _, item in services.menu_rows(restaurant)):
        messages.error(request, "Add your menu with prices before matching again.")
    else:
        match, reason = llm_match.start(restaurant, user=request.user)
        if not match:
            messages.error(request, reason)
        elif match.status == "complete":
            messages.info(request, "These menus have already been checked with the latest rules.")
        else:
            messages.success(request, "Checking all food sections using your saved menus.")
    return redirect("app-pricecheck")
