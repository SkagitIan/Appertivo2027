"""The watch list page. Everything here reads and writes stored data; nothing calls a provider."""
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.services import is_staff_preview, primary_restaurant

from . import owner, watch
from .models import WatchedDish, WatchEntry, WatchSettings

FILTERS = [("all", "All"), ("below", "Below"), ("in_line", "Within range"), ("above", "Above"), ("unavailable", "Unavailable"),
           ("review", "Needs review"), ("paused", "Paused"), ("archived", "Archived")]
SORTS = [("changed", "Recently changed"), ("gap", "Largest gap"), ("review", "Needs review")]


class SettingsForm(forms.ModelForm):
    interval_days = forms.TypedChoiceField(label="Check", coerce=int, choices=[(7, "Weekly"), (14, "Every 2 weeks"), (30, "Monthly")])
    min_dollars = forms.DecimalField(label="Alert at $ change", min_value=Decimal(0), max_value=Decimal(100), decimal_places=2)
    min_percent = forms.DecimalField(label="or % change", min_value=Decimal(0), max_value=Decimal(100), decimal_places=1)
    email = forms.BooleanField(label="Email me alerts", required=False)

    class Meta:
        model = WatchSettings
        fields = ["interval_days", "min_dollars", "min_percent", "email"]


def _matches(item, chosen):
    state = item["dish"].status
    if chosen in ("archived", "paused"):
        return state == chosen
    if state == WatchedDish.Status.ARCHIVED:
        return False
    if chosen == "review":
        return bool(item["review"])
    return chosen == "all" or item["status"] == chosen


def _ordered(items, sort):
    if sort == "gap":
        return sorted(items, key=lambda i: -abs(i["latest"].gap or 0) if i["latest"] else 0)
    if sort == "review":
        return sorted(items, key=lambda i: (not i["review"], -len(i["review"])))
    return sorted(items, key=lambda i: i["changed"].checked_at.timestamp() if i["changed"] else 0, reverse=True)


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    report = owner.report(restaurant, request.user)
    everything = watch.items(restaurant)
    # Dishes starred before history existed, or while matching was running, get their baseline on the first visit.
    missing = [i["dish"] for i in everything if not i["latest"] and i["dish"].status == WatchedDish.Status.ACTIVE]
    if missing and not is_staff_preview(request) and watch.record(restaurant, WatchEntry.Source.ADDED, only=missing, report=report):
        everything = watch.items(restaurant)
    chosen = request.GET.get("status") if request.GET.get("status") in dict(FILTERS) else "all"
    sort = request.GET.get("sort") if request.GET.get("sort") in dict(SORTS) else "changed"
    items = _ordered([i for i in everything if _matches(i, chosen)], sort)
    rows = {r["name"]: r for r in report["rows"]}
    for item in items:
        item["row"] = rows.get(item["dish"].dish_name)
    known = {i["dish"].dish_name for i in everything}
    chips = [{"key": key, "label": label, "count": sum(1 for i in everything if _matches(i, key))} for key, label in FILTERS]
    active = [i for i in everything if i["dish"].status != WatchedDish.Status.ARCHIVED]
    prefs = watch.preferences(restaurant)
    response = render(request, "workspace/price_check/watchlist.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "items": items, "watched_total": len(everything),
        "rows": [i["row"] for i in items if i["row"]], "sales_key": restaurant.pk, "addable": sorted(n for n in rows if n not in known),
        "chips": [c for c in chips if c["count"] or c["key"] in ("all", chosen)], "sorts": SORTS, "headline": _headline(active), "chosen": chosen, "sort": sort, "settings_form": SettingsForm(instance=prefs),
        "monitor": report["monitor"], "can_scan": report["monitor"]["active"] or request.user.is_staff,
        "waiting": report["waiting_on_model"] or report["running"], "stale": report["stale"], "as_of_date": report["as_of_date"], **nav_context("watchlist", request.user)})
    if not is_staff_preview(request):
        watch.mark_seen(restaurant)
    return response


def _headline(active):
    """One plain sentence about the list, like the finding on My Menu."""
    total = len(active)
    if not total:
        return "Star a dish to start tracking its local price."
    changed = sum(1 for i in active if i["unseen"])
    if changed:
        return f"{changed} of {total} watched dish{'es' if total != 1 else ''} changed since your last visit."
    review = sum(1 for i in active if i["review"])
    if review:
        return f"{review} of {total} watched dish{'es' if total != 1 else ''} need{'s' if review == 1 else ''} a closer look."
    return f"No changes across your {total} watched dish{'es' if total != 1 else ''}."


def _back(request):
    return redirect("app-pricecheck-watchlist")


@owner_app
@require_POST
def add(request):
    restaurant = primary_restaurant(request.user)
    try:
        watch.add(restaurant, request.POST.get("dish", ""))
        messages.success(request, "Added to your watch list.")
    except watch.Refused as refusal:
        messages.error(request, str(refusal))
    return _back(request)


@owner_app
@require_POST
@rate_limit("watch_refresh", 30, 3600)
def refresh(request):
    """Compare again with the menus already stored. Free."""
    restaurant = primary_restaurant(request.user)
    checked = watch.record(restaurant, WatchEntry.Source.MANUAL)
    if checked is None:
        messages.info(request, "Your comparison is still being rebuilt. Try again in a few minutes.")
    else:
        messages.success(request, f"Checked {checked} dish{'es' if checked != 1 else ''} against the saved menus.")
    return _back(request)


@owner_app
@require_POST
def save_settings(request):
    restaurant = primary_restaurant(request.user)
    form = SettingsForm(request.POST, instance=watch.preferences(restaurant))
    if form.is_valid():
        form.save()
        messages.success(request, "Alert settings saved.")
    else:
        messages.error(request, "Check the alert amounts and try again.")
    return _back(request)


@owner_app
@require_POST
def item(request, watched_id, action):
    restaurant = primary_restaurant(request.user)
    dish = get_object_or_404(WatchedDish, pk=watched_id, restaurant=restaurant)
    status = {"pause": WatchedDish.Status.PAUSED, "resume": WatchedDish.Status.ACTIVE, "restore": WatchedDish.Status.ACTIVE, "archive": WatchedDish.Status.ARCHIVED}
    if action == "delete":
        dish.delete()
        messages.success(request, "Removed, with its history.")
    elif action in status:
        if action == "restore" and watch.current(restaurant).count() >= watch.MAX_WATCHED:
            messages.error(request, "Your watch list is full.")
        else:
            dish.status = status[action]
            dish.save(update_fields=["status"])
            messages.success(request, {"pause": "Paused.", "resume": "Watching again.", "restore": "Restored.", "archive": "Archived."}[action])
    elif action == "note":
        dish.note = request.POST.get("note", "").strip()[:1000]
        dish.save(update_fields=["note"])
        messages.success(request, "Note saved.")
    elif action == "refresh" and dish.status == WatchedDish.Status.ACTIVE:
        if watch.record(restaurant, WatchEntry.Source.MANUAL, only=[dish]) is None:
            messages.info(request, "Your comparison is still being rebuilt. Try again in a few minutes.")
        else:
            messages.success(request, "Checked against the saved menus.")
    return _back(request)
