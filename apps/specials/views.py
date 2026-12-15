import re

from django.contrib import messages
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.menu_source import restaurant_menu
from apps.workspace.navigation import nav_context
from apps.workspace.services import primary_restaurant

from .models import SavedSpecial, SpecialRequest
from .services import SpecialsRefused, _limit, create_request, requests_this_week, start

ACTIVE = (SpecialRequest.Status.PENDING, SpecialRequest.Status.RUNNING)


def _restaurant(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        raise Http404
    return restaurant


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    requests_qs = restaurant.special_requests.defer("image")
    latest = requests_qs.first()
    working = bool(latest and latest.status in ACTIVE)
    current = latest if latest and latest.status == "complete" and latest.ideas and not latest.dismissed else None
    saved_names = set(restaurant.saved_specials.values_list("name", flat=True))
    past = [r for r in requests_qs.filter(status="complete", dismissed=False).exclude(ideas=[])[:24] if not current or r.pk != current.pk]
    menu = restaurant_menu(restaurant)
    return render(request, "workspace/specials/specials.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "latest": latest, "working": working,
        "current": current, "best": current.ideas[0] if current else None, "past": past,
        "saved_names": saved_names, "saved_count": len(saved_names), "menu_source": menu["source"], "menu_count": len(menu["items"]),
        "drafts_left": max(0, _limit("MAX_PER_WEEK", 20) - requests_this_week(restaurant.organization)),
        "prefill": request.session.pop("specials_prefill", "") or (latest.ingredients if latest and latest.status == "failed" else ""), **nav_context("specials", request.user),
    })


@owner_app
def image(request, request_id):
    """The generated photo, only for the owner's own restaurant."""
    record = get_object_or_404(SpecialRequest, pk=request_id, restaurant=_restaurant(request), image_status="ready")
    response = HttpResponse(bytes(record.image), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=86400"
    return response


@owner_app
def image_status(request, request_id):
    record = get_object_or_404(SpecialRequest.objects.defer("image"), pk=request_id, restaurant=_restaurant(request))
    return JsonResponse({"status": record.image_status or "none"})


@owner_app
@require_POST
@rate_limit("special_edit", 120, 3600)
def dismiss(request, request_id):
    """Remove one from the owner's list. It still counts as already suggested, so it is not offered again."""
    record = get_object_or_404(SpecialRequest.objects.defer("image"), pk=request_id, restaurant=_restaurant(request))
    record.dismissed = True
    record.save(update_fields=["dismissed"])
    return redirect(_back(request, "app-specials"))


@owner_app
@require_POST
@rate_limit("specials", 30, 3600)
def generate(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    latest = restaurant.special_requests.first()
    if latest and latest.status in ACTIVE:
        return redirect("app-specials")
    ingredients, notes = request.POST.get("ingredients", ""), request.POST.get("notes", "")
    try:
        record, reused = create_request(restaurant, ingredients, notes, user=request.user)
    except SpecialsRefused as refusal:
        request.session["specials_prefill"] = ingredients[:1200]
        messages.error(request, str(refusal))
        return redirect("app-specials")
    start(record)
    messages.success(request, "Here is your earlier answer again." if reused else "Finding your best special. This takes a minute or so; you can leave this page open.")
    return redirect("app-specials")


def _tags_from(text):
    out = []
    for raw in re.split(r"[,\n]", text or ""):
        tag = re.sub(r"[^a-z0-9 \-]", "", raw.lower()).strip()[:30]
        if tag and tag not in out:
            out.append(tag)
    return out[:SavedSpecial.MAX_TAGS]


@owner_app
@require_POST
@rate_limit("special_save", 60, 3600)
def save(request, request_id, index):
    restaurant = _restaurant(request)
    record = get_object_or_404(SpecialRequest.objects.defer("image"), pk=request_id, restaurant=restaurant)
    if not (0 <= index < len(record.ideas)):
        raise Http404
    idea = record.ideas[index]
    price = idea.get("price") or None
    SavedSpecial.objects.get_or_create(restaurant=restaurant, name=idea["name"], defaults={
        "request": record, "created_by": request.user, "description": idea.get("description", ""), "price": price, "uses": idea.get("uses", []),
        "why": idea.get("why", ""), "tags": idea.get("tags", [])[:SavedSpecial.MAX_TAGS]})
    messages.success(request, f"Saved “{idea['name']}”.")
    return redirect(_back(request, "app-specials"))


def _back(request, default):
    target = request.POST.get("next", "")
    return target if target.startswith("/app/") and not target.startswith("//") else default


@owner_app
def saved(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    everything = list(restaurant.saved_specials.all())
    counts = {}
    for item in everything:
        for tag in item.tags:
            counts[tag] = counts.get(tag, 0) + 1
    tag, query = request.GET.get("tag", "").strip().lower(), request.GET.get("q", "").strip()[:80]
    qs = restaurant.saved_specials.all()
    if tag:
        qs = qs.filter(tags__contains=[tag])
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(description__icontains=query) | Q(tags__icontains=query))
    return render(request, "workspace/specials/saved.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "items": qs.select_related("request").defer("request__image"), "tag_counts": sorted(counts.items(), key=lambda t: (-t[1], t[0])),
        "active_tag": tag, "query": query, "total": len(everything), **nav_context("specials", request.user)})


@owner_app
@require_POST
@rate_limit("special_edit", 120, 3600)
def edit_saved(request, pk):
    item = get_object_or_404(SavedSpecial, pk=pk, restaurant=_restaurant(request))
    action = request.POST.get("action", "")
    if action == "delete":
        item.delete()
        messages.success(request, "Removed from your saved specials.")
    elif action == "add_tags":
        item.tags = (item.tags + [t for t in _tags_from(request.POST.get("tags", "")) if t not in item.tags])[:SavedSpecial.MAX_TAGS]
        item.save(update_fields=["tags"])
    elif action == "remove_tag":
        tag = request.POST.get("tag", "").lower()
        item.tags = [t for t in item.tags if t != tag]
        item.save(update_fields=["tags"])
    return redirect(_back(request, "app-specials-saved"))
