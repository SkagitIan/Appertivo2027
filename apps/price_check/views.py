"""Staff pages for the menu price check experiment. Staff only (404 for everyone else)."""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.market_data.models import AcquisitionRun
from apps.restaurants.models import ExternalBusinessIdentity, Restaurant
from apps.staff_console.access import staff_only
from apps.workspace.services import RestaurantAlreadyClaimed
from . import services


@staff_only
def home(request):
    plan, picked = None, None
    if request.GET.get("restaurant", "").isdigit():
        picked = Restaurant.objects.filter(pk=request.GET["restaurant"]).exclude(venue=None).first()
        if picked is None:
            raise Http404
        plan = services.plan(picked)
    runs = AcquisitionRun.objects.filter(kind=AcquisitionRun.Kind.PRICE).select_related("restaurant").order_by("-id")[:15]
    return render(request, "staff/price_check.html", {
        "restaurants": Restaurant.objects.exclude(venue=None).order_by("name")[:300], "runs": runs, "plan": plan, "picked": picked, "nav": "price"})


@staff_only
@require_POST
def start(request):
    place_id, name = request.POST.get("place_id", "").strip(), request.POST.get("name", "").strip()
    if place_id:
        if not name:
            messages.error(request, "Add the restaurant's name next to its place id.")
            return redirect("price-check-home")
        try:
            record = services.prospect_restaurant(request.user, place_id, name)
        except RestaurantAlreadyClaimed:
            existing = ExternalBusinessIdentity.objects.filter(provider="google_places", external_id=place_id).select_related("restaurant").first()
            messages.error(request, "That place already belongs to an account." + (f" Pick {existing.restaurant.name} from the list instead." if existing else ""))
            return redirect("price-check-home")
        except Exception:  # Google lookup failures: say so, never a stack trace
            messages.error(request, "Couldn't load that place from Google. Check the place id.")
            return redirect("price-check-home")
    else:
        record = get_object_or_404(Restaurant, pk=request.POST.get("restaurant") or 0)
    try:
        run = services.start(record, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("price-check-home")
    messages.success(request, f"Started the price check for {record.name} (run {run.pk}). This page updates as it goes.")
    return redirect("price-check-detail", pk=record.pk)


@staff_only
def detail(request, pk):
    from . import audit

    restaurant = get_object_or_404(Restaurant.objects.select_related("venue"), pk=pk)
    run = services.latest_run(restaurant)
    data = services.comparison(restaurant)
    return render(request, "staff/price_check_detail.html", {
        "restaurant": restaurant, "run": run, "progress": services.run_progress(run) if run else {}, "data": data, "audit": audit.report(restaurant.venue, data) if data else None,
        "running": bool(run and run.status == AcquisitionRun.Status.RUNNING), "nav": "price"})


@staff_only
@require_POST
def add(request, pk):
    restaurant = get_object_or_404(Restaurant.objects.select_related("venue"), pk=pk)
    name = request.POST.get("name", "").strip()[:120]
    if not name:
        messages.error(request, "Type the name of the place to add.")
    else:
        try:
            venue = services.add_competitor(restaurant, name, user=request.user)
            messages.success(request, f"Added {venue.name}, {venue.address}. Start a new check to read its menu.")
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception:
            messages.error(request, "Couldn't look that up on Google just now.")
    return redirect("price-check-detail", pk=restaurant.pk)


@staff_only
@require_POST
def match(request, pk):
    from apps.price_check import llm_match

    restaurant = get_object_or_404(Restaurant.objects.select_related("venue"), pk=pk)
    record, reason = llm_match.start(restaurant, user=request.user)
    (messages.success if record else messages.error)(request, reason)
    return redirect("price-check-detail", pk=restaurant.pk)
