"""Owner pages for the stored Appertivo insight views."""

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.services import primary_restaurant

from apps.workspace import subscription

from . import insights, opportunity_analysis, owner
from .models import MenuOpportunityRun, SavedOpportunity


def _base(request, active, **extra):
    restaurant = primary_restaurant(request.user)
    return {"restaurant": restaurant, "restaurant_name": restaurant.name if restaurant else "Your restaurant",
            "plans": subscription.plans(), **nav_context(active, request.user), **extra}


@owner_app
def neighborhood(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    has_access = owner.can_use(restaurant, request.user)
    snapshot = insights.neighborhood_snapshot(restaurant) if has_access else {"available": False}
    return render(request, "workspace/neighborhood.html", _base(request, "neighborhood", snapshot=snapshot,
                                                                 has_access=has_access))


@owner_app
def opportunities(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    has_access = owner.can_use(restaurant, request.user)
    latest = MenuOpportunityRun.objects.filter(restaurant=restaurant).first() if has_access else None
    complete_runs = list(MenuOpportunityRun.objects.filter(restaurant=restaurant, status=MenuOpportunityRun.Status.COMPLETE)[:8]) if has_access else []
    complete = complete_runs[0] if complete_runs else None
    saved = list(SavedOpportunity.objects.filter(restaurant=restaurant)) if has_access else []
    saved_keys = {item.opportunity_key for item in saved}
    result = complete.result if complete else {}
    opportunities = []
    for run in complete_runs:
        for item in (run.result or {}).get("opportunities", []):
            if any(opportunity_analysis._same_idea(item.get("name", ""), old.get("name", "")) for old in opportunities):
                continue
            is_saved = item.get("key") in saved_keys or any(
                opportunity_analysis._same_idea(item.get("name", ""), saved_item.name) for saved_item in saved
            )
            opportunities.append({**item, "saved": is_saved, "source_run_id": run.pk})
    result = {**result, "opportunities": opportunities}
    data = {**result, "available": bool(complete), "opportunities": opportunities,
            "reason": ("That read could not finish. Nothing was charged; try again in a moment." if latest and latest.status == MenuOpportunityRun.Status.FAILED else
                       "Ask Appertivo to read your menu against the regional profile and nearby menus.")}
    return render(request, "workspace/opportunities.html", _base(
        request, "opportunities", data=data, has_access=has_access, latest_run=latest, complete_run=complete,
        saved=saved, working=bool(latest and latest.status in (MenuOpportunityRun.Status.PENDING, MenuOpportunityRun.Status.RUNNING)),
        opportunities_left=max(0, opportunity_analysis._config().get("MAX_PER_DAY", 3) - opportunity_analysis.runs_today(restaurant)) if has_access else 0,
    ))


@owner_app
@require_POST
@rate_limit("menu_opportunities_start", 6, 3600)
def start_opportunities(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    if not owner.can_use(restaurant, request.user):
        messages.error(request, owner.NO_ACCESS)
        return redirect("app-opportunities")
    mode = MenuOpportunityRun.Mode.MORE if request.POST.get("mode") == "more" else MenuOpportunityRun.Mode.FIRST
    try:
        run = opportunity_analysis.create_run(restaurant, request.user, mode=mode)
        opportunity_analysis.start(run)
        messages.success(request, "Your saved menus are being read for distinct opportunities." if run.status != MenuOpportunityRun.Status.COMPLETE else "Your saved opportunity read is ready.")
    except opportunity_analysis.OpportunityRefused as refusal:
        messages.error(request, str(refusal))
    return redirect("app-opportunities")


@owner_app
@require_POST
def save_opportunity(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    if not owner.can_use(restaurant, request.user):
        messages.error(request, owner.NO_ACCESS)
        return redirect("app-opportunities")
    run = MenuOpportunityRun.objects.filter(restaurant=restaurant, pk=request.POST.get("run_id"), status=MenuOpportunityRun.Status.COMPLETE).first()
    key = (request.POST.get("key") or "").strip()
    item = next((item for item in ((run.result or {}).get("opportunities") if run else []) if item.get("key") == key), None)
    if item is None:
        messages.error(request, "That opportunity has changed. Run the list again to save it.")
        return redirect("app-opportunities")
    saved = SavedOpportunity.objects.filter(restaurant=restaurant, opportunity_key=key).first()
    if saved is None:
        saved = next((candidate for candidate in SavedOpportunity.objects.filter(restaurant=restaurant)
                      if opportunity_analysis._same_idea(candidate.name, item.get("name", ""))), None)
    if request.POST.get("action") == "remove":
        if saved:
            saved.delete()
        messages.success(request, f"Removed {item.get('name', 'that idea')} from your saved list.")
    else:
        defaults = {"name": item.get("name", "")[:200], "kind": item.get("kind", "")[:40], "category": item.get("category", "")[:120],
                    "summary": item.get("summary", ""), "why_fit": item.get("why_fit", ""), "next_step": item.get("next_step", ""),
                    "evidence_ids": item.get("evidence_ids", []), "source_run": run}
        if saved:
            saved.opportunity_key = key
            for field, value in defaults.items():
                setattr(saved, field, value)
            saved.save()
        else:
            SavedOpportunity.objects.create(restaurant=restaurant, opportunity_key=key, **defaults)
        messages.success(request, f"Saved {item.get('name', 'that idea')}.")
    return redirect("app-opportunities")
