from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from .forms import RestaurantForm, SettingsForm
from .navigation import nav_context
from .services import primary_restaurant, recent_research_jobs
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


@login_required
def overview(request):
    jobs = list(recent_research_jobs(request.user))
    first_name = (request.user.display_name.split() or [""])[0]
    tools = [{**tool, "url": reverse(tool["url_name"], args=[tool["arg"]] if tool["arg"] else [])} for tool in TOOLS]
    return render(request, "workspace/overview.html", _context(
        request, "overview",
        greeting=_greeting(), first_name=first_name, jobs=jobs, latest_job=jobs[0] if jobs else None, tools=tools,
        core_count=sum(1 for t in TOOLS if t["kind"] == "core-tool"), free_count=sum(1 for t in TOOLS if t["kind"] == "free-tool"),
    ))


@login_required
def competitive(request):
    return render(request, "workspace/competitive.html", _context(request, "competitive", jobs=list(recent_research_jobs(request.user, 10))))


@login_required
def tool_soon(request, slug):
    page = SOON_PAGES.get(slug)
    if page is None:
        raise Http404("Unknown tool")
    return render(request, "workspace/tool_soon.html", _context(request, slug, page=page))


@login_required
def my_restaurant(request):
    restaurant = primary_restaurant(request.user)
    form = None
    if restaurant is not None:
        form = RestaurantForm(request.POST or None, instance=restaurant)
        if request.method == "POST" and form.is_valid():
            form.save()
            messages.success(request, "Restaurant details saved.")
            return redirect("app-restaurant")
    return render(request, "workspace/restaurant.html", _context(request, "restaurant", form=form))


@login_required
def settings_page(request):
    form = SettingsForm(request.POST or None, initial={"display_name": request.user.display_name})
    if request.method == "POST" and form.is_valid():
        request.user.display_name = form.cleaned_data["display_name"].strip()
        request.user.save(update_fields=["display_name"])
        messages.success(request, "Settings saved.")
        return redirect("app-settings")
    return render(request, "workspace/settings.html", _context(request, "settings", form=form))
