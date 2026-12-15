"""Your menu: the one place an owner adds or replaces their menu (photos, PDF, text file or pasted text).

Nothing is read or sent to AI inside the request. Files are saved, a background job reads them into structured items
(`market_data.process_menu_upload`, same reader as the competitive report), and every tool then uses the newest menu.
"""
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import quote
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.market_data.models import MenuUpload
from apps.market_data.services import menu_upload as uploads
from apps.market_data.services.runner import finish_menu_upload, start_owner_menu_run

from .access import owner_app
from .menu_source import restaurant_menu
from .navigation import nav_context
from .services import primary_restaurant


def _next(request):
    target = request.POST.get("next") or request.GET.get("next") or ""
    return target if target.startswith("/app/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}) else None


def _sections(items, per_section=6):
    groups = {}
    for item in items:
        groups.setdefault((item["category"] or "Menu").strip().title(), []).append(item)
    return [{"name": name, "count": len(rows), "items": rows[:per_section]} for name, rows in groups.items()]


def _back_to_menu(request):
    target = _next(request)
    return redirect(f"{reverse('app-menu')}?next={quote(target)}" if target else "app-menu")


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    menu = restaurant_menu(restaurant)
    recent = MenuUpload.objects.filter(venue_id=restaurant.venue_id).order_by("-created_at")[:6] if restaurant.venue_id else []
    reading = any(u.status == MenuUpload.Status.PENDING for u in recent)
    failed = next((u for u in recent if u.status == MenuUpload.Status.FAILED and u.error), None) if not reading else None
    return render(request, "workspace/menu_page.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "menu": menu, "menu_count": len(menu["items"]),
        "sections": _sections(menu["items"]), "reading": reading, "failed": failed, "next": _next(request) or "",
        "has_venue": restaurant.venue_id is not None, "max_mb": uploads.limit("MAX_BYTES") // (1024 * 1024), "max_files": uploads.limit("MAX_FILES"),
        **nav_context("overview", request.user)})


@owner_app
@require_POST
@rate_limit("menu_upload", 12, 3600)
def submit(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    try:
        run = start_owner_menu_run(restaurant, user=request.user)
    except ValueError:
        messages.error(request, "Finish setting up your restaurant first, then add your menu.")
        return _back_to_menu(request)
    try:
        saved = uploads.save_uploads(run, request.FILES.getlist("menu_files"), request.POST.get("menu_text", ""))
    except uploads.UploadProblem as problem:
        run.delete()
        messages.error(request, str(problem))
        return _back_to_menu(request)

    def defer():
        from apps.market_data.tasks import process_menu_upload

        process_menu_upload.defer(run_id=run.pk)

    if settings.MARKET_DATA.get("DISPATCH") == "inline":
        finish_menu_upload(run.pk)
    else:
        transaction.on_commit(defer)
    messages.success(request, f"Got it. Reading {len(saved)} item{'s' if len(saved) != 1 else ''}; this takes a minute or two.")
    return _back_to_menu(request)
