from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.menu_acquisition.services import acquire_menu
from apps.workspace.access import owner_app
from apps.workspace.menu_source import restaurant_menu
from apps.workspace.navigation import nav_context
from apps.workspace.services import primary_restaurant

from .models import DeliveryBuild
from .services import build as service


def copy_text(result):
    """The ranked delivery list as plain text the owner can paste into a platform or a doc."""
    lines = [f"{e['rank']}. {e['name']}" + (f" - ${e['price']}" if e["price"] else "") for e in result.get("menu", [])]
    for idea in result.get("ideas", []):
        lines.append(f"NEW: {idea['name']}" + (f" - ${idea['price']}" if idea["price"] else "") + f": {idea['description']}")
    return "\n".join(lines)


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    menu = restaurant_menu(restaurant)
    latest = restaurant.delivery_builds.first()
    left = max(0, service._limit("MAX_PER_DAY", 3) - service.builds_today(restaurant.organization))
    result = latest.result if latest and latest.status == DeliveryBuild.Status.COMPLETE else None
    return render(request, "workspace/delivery_builder/page.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "menu_source": menu["source"], "menu_count": len(menu["items"]), "build": latest,
        "result": result, "working": bool(latest and latest.status in (DeliveryBuild.Status.PENDING, DeliveryBuild.Status.RUNNING)),
        "copy_text": copy_text(result) if result else "", "builds_left": left, "has_venue": restaurant.venue_id is not None, **nav_context("delivery")})


@owner_app
@require_POST
@rate_limit("delivery_build", 10, 3600)
def build(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    latest = restaurant.delivery_builds.first()
    if latest and latest.status in (DeliveryBuild.Status.PENDING, DeliveryBuild.Status.RUNNING):
        return redirect("app-delivery")
    try:
        record = service.create_build(restaurant, request.user)
    except service.BuildRefused as refusal:
        messages.error(request, str(refusal))
        return redirect("app-delivery")
    service.start(record)
    messages.success(request, "Here are your results again." if record.status == DeliveryBuild.Status.COMPLETE else "Building your delivery menu. This takes a minute or two; you can leave this page open.")
    return redirect("app-delivery")


@owner_app
@require_POST
@rate_limit("menu_import", 20, 3600)
def import_menu(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    raw_text = request.POST.get("menu_text", "")
    uploaded = request.FILES.get("menu_file")
    if uploaded:
        if uploaded.size > 5 * 1024 * 1024:
            messages.error(request, "Keep menu files under 5 MB.")
            return redirect("app-delivery")
        raw_text = uploaded.read().decode("utf-8", errors="ignore")
    if len(raw_text.strip()) < 10:
        messages.error(request, "Paste your menu or upload a text-based menu file first.")
        return redirect("app-delivery")
    try:
        acquire_menu(restaurant, raw_text, source_kind="upload" if uploaded else "manual", source_name=uploaded.name if uploaded else "Pasted menu", user=request.user, organization=restaurant.organization)
    except Exception as exc:
        messages.error(request, f"We couldn't read that menu yet: {str(exc)[:180]}")
    else:
        messages.success(request, "Menu saved. Now build your delivery menu.")
    return redirect("app-delivery")
