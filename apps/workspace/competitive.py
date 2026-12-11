"""Competitive analysis for owners: start after purchase, review the competitor list, watch it build, read the report.

Views parse requests and check access; run logic lives in apps.market_data.services.runner. Every query goes
through primary_restaurant (the user's own organizations), so an owner only ever sees their own run.
"""
from django.conf import settings
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorChoice, Venue
from apps.market_data.services.competitors import review_candidates
from apps.market_data.services.runner import active_run, confirm_competitors, owner_runs_left, start_run
from apps.market_data.services.venues import subject_place_id
from apps.market_synthesis.api import wow_moments

from apps.accounts.ratelimit import rate_limit
from .access import owner_app
from .onboarding import PLACE_ID_PATTERN
from .report_chain import ACTIVE_STAGES
from .scorecard import latest_run, scorecard_for
from .sample_report import sample_run
from .services import primary_restaurant, tool_statuses
from .views import _context

Kind = AcquisitionTask.Kind
LANES = [  # what the owner watches while the report builds, in the order it usually finishes
    ("details", "Google listings", [Kind.DETAILS]),
    ("reviews", "Google reviews", [Kind.REVIEWS]),
    ("crawl", "Websites", [Kind.CRAWL]),
    ("menu", "Menus and prices", [Kind.MENU]),
    ("search", "Google search results", [Kind.SEARCH, Kind.REGION]),
    ("local", "Local food research", [Kind.REGION_PROFILE]),
]


def has_purchased(restaurant):
    return restaurant is not None and tool_statuses(restaurant.organization).get("competitive") == "selected"


def start_owner_analysis(user, restaurant):
    """Start an owner-reviewed run if the owner bought the tool and has a run left. Returns (run, problem)."""
    if not has_purchased(restaurant):
        return None, "Add Competitive Analysis to your tools first."
    running = active_run(restaurant)
    if running:
        return running, ""
    if not subject_place_id(restaurant):
        return None, "Link your restaurant to Google Maps first (My restaurant)."
    if owner_runs_left(restaurant.organization) <= 0:
        return None, "You've used this month's competitive analysis. A new one opens 30 days after the last."
    return start_run(restaurant, user=user, owner_review=True), ""


def _phase(run):
    resolve = run.tasks.filter(kind__in=[Kind.DISCOVER, Kind.RESOLVE]).exclude(status__in=AcquisitionTask.TERMINAL).exists()
    if run.awaiting_review:
        return "finding" if resolve or not run.tasks.filter(kind=Kind.RESOLVE).exists() else "review"
    return "building"


def _lanes(run):
    tasks = list(run.tasks.values_list("kind", "status"))
    rows = []
    for key, label, kinds in LANES:
        mine = [status for kind, status in tasks if kind in kinds]
        if not mine:
            continue
        done = sum(1 for status in mine if status in AcquisitionTask.TERMINAL)
        rows.append({"key": key, "label": label, "done": done, "total": len(mine), "pct": round(done / len(mine) * 100)})
    return rows


FACT_KINDS = (Kind.REVIEWS, Kind.MENU, Kind.REGION_PROFILE)


def _facts(run, limit=8):
    """What has been found so far, newest first: the plain-English result line of each finished collection task. Stored data only."""
    tasks = (run.tasks.filter(kind__in=FACT_KINDS, status__in=[AcquisitionTask.Status.SUCCEEDED, AcquisitionTask.Status.CACHED])
             .exclude(detail="").select_related("venue", "region").order_by("-finished_at")[:limit])
    return [f"{task.venue.name if task.venue else 'Your town'}: {task.detail}" for task in tasks]


def _status(run):
    return {"phase": _phase(run), "lanes": _lanes(run), "status": run.status, "facts": _facts(run)}


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    run = active_run(restaurant) if restaurant else None
    if run and run.owner_review:
        phase = _phase(run)
        extra = {"run": run, "phase": phase, "lanes": _lanes(run), "facts": _facts(run), "cap": settings.MARKET_DATA["MAX_OWNER_COMPETITORS"]}
        if phase == "review":
            extra["candidates"] = [{"venue": venue, "entry": entry, "added": entry is None,
                                    "miles": round(entry.distance_meters / 1609.34, 1) if entry and entry.distance_meters else None}
                                   for venue, entry in review_candidates(run)]
        return render(request, "workspace/competitive_progress.html", _context(request, "competitive", **extra))
    card = scorecard_for(restaurant, sort=request.GET.get("sort", "rating"))
    if card and card["run"].owner_viewed_at is None:
        AcquisitionRun.objects.filter(pk=card["run"].pk).update(owner_viewed_at=timezone.now())
    purchased = has_purchased(restaurant)
    return render(request, "workspace/competitive.html", _context(
        request, "competitive", card=card, wow=wow_moments(card["run"].subject) if card else [], writing=bool(card) and card["run"].report_stage in ACTIVE_STAGES,
        needs_menu=bool(card) and card["run"].report_stage == "needs_menu", menu_uploads=list(card["run"].menu_uploads.all()) if card else [],
        menu_reading=bool(card) and card["run"].menu_uploads.filter(status="pending").exists(),
        sample_available=sample_run() is not None, purchased=purchased, runs_left=owner_runs_left(restaurant.organization) if restaurant else 0))


@owner_app
@require_POST
def start(request):
    run, problem = start_owner_analysis(request.user, primary_restaurant(request.user))
    if problem:
        messages.error(request, problem)
    return redirect("app-competitive")


@owner_app
@require_GET
@never_cache
def status(request):
    restaurant = primary_restaurant(request.user)
    run = active_run(restaurant) if restaurant else None
    if run is None or not run.owner_review:
        return JsonResponse({"phase": "done"})
    return JsonResponse(_status(run))


def _review_run(request):
    restaurant = primary_restaurant(request.user)
    run = active_run(restaurant) if restaurant else None
    if run is None or not run.owner_review or _phase(run) != "review":
        raise Http404
    return restaurant, run


@owner_app
@require_POST
def add(request):
    """Add a competitor the owner found with the Places search. Only places they were shown can be added."""
    restaurant, run = _review_run(request)
    place_id = request.POST.get("place_id", "")
    suggestion = request.session.get("places_suggestions", {}).get(place_id)
    if not PLACE_ID_PATTERN.match(place_id) or not suggestion:
        messages.error(request, "Search for the restaurant again, then pick it from the list.")
    elif place_id == subject_place_id(restaurant):
        messages.error(request, "That's your own restaurant.")
    elif len(review_candidates(run)) >= settings.MARKET_DATA["MAX_OWNER_COMPETITORS"] and not Venue.objects.filter(
            google_place_id=place_id, owner_choices__restaurant=restaurant, owner_choices__choice=CompetitorChoice.Choice.INCLUDE).exists():
        messages.error(request, f"Your list is full ({settings.MARKET_DATA['MAX_OWNER_COMPETITORS']}). Remove one to add another.")
    else:
        venue, _ = Venue.objects.get_or_create(google_place_id=place_id, defaults={
            "name": suggestion["name"][:200] or "Restaurant", "address": suggestion["address"][:300]})
        CompetitorChoice.objects.update_or_create(restaurant=restaurant, venue=venue,
                                                  defaults={"choice": CompetitorChoice.Choice.INCLUDE, "created_by": request.user})
        messages.success(request, f"Added {venue.name}.")
    return redirect("app-competitive")


@owner_app
@require_POST
def confirm(request):
    """The owner confirmed the list (unchecked ones are left out from now on). Start building the report."""
    _, run = _review_run(request)
    keep = [pk for pk in request.POST.getlist("keep") if pk.isdigit()]
    if not keep:
        messages.error(request, "Keep at least one competitor.")
        return redirect("app-competitive")
    confirm_competitors(run, keep, user=request.user)
    return redirect("app-competitive")


def _menu_run(restaurant):
    """The finished run that is waiting on the owner's menu, or None."""
    run = latest_run(restaurant)
    return run if run is not None and run.report_stage == "needs_menu" else None


@owner_app
@require_POST
@rate_limit("menu_upload", 12, 3600)
def menu_upload(request):
    """Save the owner's menu files and queue the background read. Nothing is read or sent to AI inside this request."""
    from apps.market_data.services.menu_upload import UploadProblem, save_uploads

    run = _menu_run(primary_restaurant(request.user))
    if run is None:
        raise Http404
    try:
        saved = save_uploads(run, request.FILES.getlist("menu_files"), request.POST.get("menu_text", ""))
    except UploadProblem as problem:
        messages.error(request, str(problem))
        return redirect("app-competitive")
    from django.db import transaction

    def defer():
        from apps.market_data.tasks import process_menu_upload

        process_menu_upload.defer(run_id=run.pk)

    if settings.MARKET_DATA.get("DISPATCH") == "inline":
        from apps.market_data.services.runner import finish_menu_upload

        finish_menu_upload(run.pk)
    else:
        transaction.on_commit(defer)
    messages.success(request, f"Got it: reading {len(saved)} item(s). Your standout findings follow, and we'll email you.")
    return redirect("app-competitive")


@owner_app
@require_POST
def menu_skip(request):
    from apps.market_data.services.runner import queue_report_chain

    run = _menu_run(primary_restaurant(request.user))
    if run is None:
        raise Http404
    queue_report_chain(run)
    messages.info(request, "OK: building your standout findings without a menu from you.")
    return redirect("app-competitive")
