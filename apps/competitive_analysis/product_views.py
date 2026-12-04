import json
from pathlib import Path

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.accounts.models import ToolAccess
from apps.restaurants.models import Restaurant

from .models import AnalysisRun, ResearchJob
from .services.product_report import published_report


SECTIONS = (
    ("overview", "Overview"),
    ("menu", "Menu"),
    ("competitors", "Competitors"),
    ("market", "Market"),
    ("ideas", "Ideas"),
)


@login_required(login_url="product-login")
@never_cache
@require_safe
def workspace(request):
    restaurants = Restaurant.objects.filter(organization__memberships__user=request.user)
    restaurant_id = request.GET.get("restaurant")
    if restaurant_id:
        if not (restaurant_id.isascii() and restaurant_id.isdecimal() and len(restaurant_id) < 19):
            raise Http404
        restaurant = get_object_or_404(restaurants, pk=int(restaurant_id))
    else:
        restaurant = restaurants.first()

    unlocked = bool(restaurant and restaurant.tool_access.filter(
        tool=ToolAccess.Tool.COMPETITIVE_ANALYSIS
    ).exists())
    report = None
    active = False
    if unlocked:
        runs = AnalysisRun.objects.filter(subject=restaurant, research_job__subject=restaurant)
        run = runs.filter(
            status__in=(AnalysisRun.Status.PUBLISHED, AnalysisRun.Status.PARTIAL),
            published_at__isnull=False,
        ).order_by("-published_at").first()
        active = ResearchJob.objects.filter(
            subject=restaurant, status__in=(ResearchJob.Status.PENDING, ResearchJob.Status.RUNNING)
        ).exists() or runs.filter(status__in=(AnalysisRun.Status.PENDING, AnalysisRun.Status.RUNNING)).exists()
        if run:
            report = published_report(run)

    return render(request, "product/workspace.html", {
        "restaurants": restaurants,
        "restaurant": restaurant,
        "sections": SECTIONS,
        "report": report,
        "unlocked": unlocked,
        "active": active,
        "storage_key": f"user-{request.user.pk}-report-{run.pk}" if report else "",
    })


@never_cache
@require_safe
def example(request):
    report = json.loads(Path(__file__).with_name("product_example.json").read_text(encoding="utf-8"))
    return render(request, "product/workspace.html", {
        "sections": SECTIONS,
        "report": report,
        "example": True,
        "storage_key": f"user-{request.user.pk}-example" if request.user.is_authenticated else "guest-example",
    })
