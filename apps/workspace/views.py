from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from django.urls import reverse
from django.utils import timezone

from .access import owner_app
from .forms import RestaurantForm, SettingsForm
from .navigation import nav_context
from .scorecard import scorecard_for
from .services import foundation_status, load_foundation, primary_restaurant, recent_research_jobs, tool_statuses
from .tool_catalog import SOON_PAGES, TOOLS


def _context(request, active, **extra):
    restaurant = primary_restaurant(request.user)
    name = restaurant.name if restaurant else ""
    context = {
        "restaurant": restaurant,
        "restaurant_name": name or "Your restaurant",
        "avatar_initial": (name or request.user.display_name or request.user.get_username() or "A")[:1].upper(),
        **nav_context(active),
    }
    context.update(extra)
    return context


def _greeting():
    hour = timezone.localtime().hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


@owner_app
def overview(request):
    jobs = list(recent_research_jobs(request.user))
    first_name = (request.user.display_name.split() or [""])[0]
    restaurant = primary_restaurant(request.user)
    picked = tool_statuses(restaurant.organization) if restaurant else {}
    tools = [{**tool, "url": reverse(tool["url_name"], args=[] if tool["available"] else [tool["key"]]), "on_list": tool["key"] in picked} for tool in TOOLS]
    return render(request, "workspace/overview.html", _context(
        request, "overview", foundation=foundation_status(restaurant) if restaurant else None,
        greeting=_greeting(), first_name=first_name, jobs=jobs, latest_job=jobs[0] if jobs else None, tools=tools,
    ))


@owner_app
def competitive(request):
    # primary_restaurant is scoped to the user's own organizations, so the scorecard only ever shows their data.
    card = scorecard_for(primary_restaurant(request.user), sort=request.GET.get("sort", "rating"))
    return render(request, "workspace/competitive.html", _context(
        request, "competitive", card=card, jobs=[] if card else list(recent_research_jobs(request.user, 10))))


@owner_app
def tool_soon(request, slug):
    page = SOON_PAGES.get(slug)
    if page is None:
        raise Http404("Unknown tool")
    return render(request, "workspace/tool_soon.html", _context(request, slug, page=page))


@owner_app
def my_restaurant(request):
    restaurant = primary_restaurant(request.user)
    form = None
    if restaurant is not None:
        form = RestaurantForm(request.POST or None, instance=restaurant)
        if request.method == "POST" and form.is_valid():
            # Fields the owner edits become their own verified data, so a later Google refresh won't overwrite them.
            restaurant = form.save(commit=False)
            restaurant.provider_managed_fields = [f for f in (restaurant.provider_managed_fields or []) if f not in form.changed_data]
            restaurant.save()
            messages.success(request, "Restaurant details saved.")
            return redirect("app-restaurant")
    return render(request, "workspace/restaurant.html", _context(
        request, "restaurant", form=form, foundation=foundation_status(restaurant) if restaurant else None))


@owner_app
@require_POST
def refresh_foundation(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("app-restaurant")
    ok, message = load_foundation(restaurant)
    (messages.success if ok else messages.error)(request, message)
    return redirect("app-restaurant")


@owner_app
def settings_page(request):
    form = SettingsForm(request.POST or None, initial={"display_name": request.user.display_name})
    if request.method == "POST" and form.is_valid():
        request.user.display_name = form.cleaned_data["display_name"].strip()
        request.user.save(update_fields=["display_name"])
        messages.success(request, "Settings saved.")
        return redirect("app-settings")
    return render(request, "workspace/settings.html", _context(request, "settings", form=form))
