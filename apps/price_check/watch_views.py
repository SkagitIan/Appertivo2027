"""The watch list page. Everything here reads and writes stored data; nothing calls a provider."""
from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.services import is_staff_preview, primary_restaurant

from . import owner, watch
from .models import WatchedDish, WatchEntry, WatchSettings

SORTS = [("changed", "Recently changed"), ("gap", "Largest gap")]


class SettingsForm(forms.ModelForm):
    email = forms.BooleanField(label="Email me alerts", required=False)

    class Meta:
        model = WatchSettings
        fields = ["email"]


def _ordered(items, sort):
    if sort == "gap":
        return sorted(items, key=lambda i: -abs(i["latest"].gap or 0) if i["latest"] else 0)
    return sorted(items, key=lambda i: i["changed"].checked_at.timestamp() if i["changed"] else 0, reverse=True)


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    report = owner.report(restaurant, request.user)
    everything = watch.items(restaurant)
    # Dishes starred before history existed, or while matching was running, get their baseline on the first visit.
    missing = [i["dish"] for i in everything if not i["latest"]]
    if missing and not is_staff_preview(request) and watch.record(restaurant, WatchEntry.Source.ADDED, only=missing, report=report):
        everything = watch.items(restaurant)
    sort = request.GET.get("sort") if request.GET.get("sort") in dict(SORTS) else "changed"
    response = render(request, "workspace/price_check/watchlist.html", {
        "restaurant_name": restaurant.name, "items": _ordered(everything, sort), "sorts": SORTS, "sort": sort,
        "settings_form": SettingsForm(instance=watch.preferences(restaurant)),
        "waiting": report["waiting_on_model"] or report["running"], "stale": report["stale"], "as_of_date": report["as_of_date"],
        **nav_context("watchlist", request.user)})
    if not is_staff_preview(request):
        watch.mark_seen(restaurant)
    return response


def _back(request):
    return redirect("app-pricecheck-watchlist")


@owner_app
@require_POST
def save_settings(request):
    restaurant = primary_restaurant(request.user)
    form = SettingsForm(request.POST, instance=watch.preferences(restaurant))
    if form.is_valid():
        form.save()
        messages.success(request, "We'll email you when a watched dish changes." if form.instance.email else "Email alerts are off.")
    return _back(request)


@owner_app
@require_POST
def remove(request, watched_id):
    restaurant = primary_restaurant(request.user)
    get_object_or_404(WatchedDish, pk=watched_id, restaurant=restaurant).delete()
    messages.success(request, "Removed, with its history.")
    return _back(request)
