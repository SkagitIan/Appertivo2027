from django.contrib import messages
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.services import primary_restaurant

from . import api, checks
from .models import MonitorCheck


@owner_app
@require_POST
@rate_limit("monitor_recheck", 6, 3600)
def recheck(request):
    """"Check again now": the owner asks for a fresh look. Monitoring plan (or staff), and the weekly limit, apply."""
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    try:
        checks.start_check(restaurant, MonitorCheck.Kind.ON_DEMAND, user=request.user, enforce_plan=not request.user.is_staff)
        messages.success(request, "Checking nearby menus again. You'll get an email when it's done, and changes will show on your list.")
    except checks.Refused as refusal:
        messages.error(request, str(refusal))
    return redirect("app-monitoring")


@owner_app
def page(request):
    """Weekly monitoring: whether it is on, what changed last time, check again now, or how to turn it on."""
    from django.shortcuts import render

    from apps.workspace.navigation import nav_context

    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    return render(request, "workspace/monitoring.html", {"restaurant": restaurant, "monitor": api.page_state(restaurant), **nav_context("monitoring", request.user)})
