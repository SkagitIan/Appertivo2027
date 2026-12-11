from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.menu_acquisition.services import acquire_menu

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.services import primary_restaurant

from .models import DeliveryMenuPlan, DeliveryMenuPlanItem
from .services import analyze_menu, clean_assumptions, import_website_menu, latest_assumptions, summarize, website_menu_for_import


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    menu = restaurant.intelligence_menus.filter(sales_channel__in=["owner_submitted", "website_imported"]).order_by("-observed_at").first()
    analysis = restaurant.delivery_menu_analyses.prefetch_related("recommendations").first()
    website = website_menu_for_import(restaurant) if menu is None else None
    context = {"restaurant": restaurant, "restaurant_name": restaurant.name, "menu": menu, "analysis": analysis,
               "summary": summarize(analysis) if analysis else None, "assumptions": latest_assumptions(restaurant),
               "plan": analysis.plans.prefetch_related("items__recommendation").first() if analysis else None,
               "from_website": bool(menu and menu.sales_channel == "website_imported"),
               "website_count": len(website["items"]) if website else 0, **nav_context("delivery")}
    return render(request, "workspace/delivery_menu.html", context)


@owner_app
@require_POST
@rate_limit("menu_import", 20, 3600)
def import_menu(request):
    restaurant = primary_restaurant(request.user)
    raw_text = request.POST.get("menu_text", "")
    uploaded = request.FILES.get("menu_file")
    if uploaded:
        if uploaded.size > 5 * 1024 * 1024:
            messages.error(request, "Keep menu files under 5 MB.")
            return redirect("app-delivery")
        raw_text = uploaded.read().decode("utf-8", errors="ignore")
    if len(raw_text.strip()) < 10:
        messages.error(request, "Paste your menu or upload a text-based menu file first.")
        return redirect("app-delivery")
    try:
        menu = acquire_menu(restaurant, raw_text, source_kind="upload" if uploaded else "manual", source_name=uploaded.name if uploaded else "Pasted menu", user=request.user, organization=restaurant.organization)
        analysis = analyze_menu(restaurant, menu)
    except Exception as exc:
        messages.error(request, f"We couldn't structure that menu yet: {str(exc)[:180]}")
        return redirect("app-delivery")
    messages.success(request, f"Menu saved. We reviewed {analysis.recommendations.count()} items.")
    return redirect("app-delivery")


@owner_app
@require_POST
def use_website_menu(request):
    restaurant = primary_restaurant(request.user)
    try:
        menu = import_website_menu(restaurant)
        analyze_menu(restaurant, menu)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "We reviewed the menu from your website. Check it over; prices come from your site as we read them.")
    return redirect("app-delivery")


@owner_app
@require_POST
def update_assumptions(request):
    restaurant = primary_restaurant(request.user)
    last = restaurant.delivery_menu_analyses.first()
    if last is None or last.menu is None:
        return redirect("app-delivery")
    analyze_menu(restaurant, last.menu, clean_assumptions(request.POST))
    messages.success(request, "Recalculated with your numbers.")
    return redirect("app-delivery")


@owner_app
@require_POST
@transaction.atomic
def apply_plan(request):
    restaurant = primary_restaurant(request.user)
    analysis = restaurant.delivery_menu_analyses.prefetch_related("recommendations").first()
    if analysis is None:
        return redirect("app-delivery")
    plan = DeliveryMenuPlan.objects.create(restaurant=restaurant, analysis=analysis)
    for position, recommendation in enumerate(analysis.recommendations.all()):
        included = request.POST.get(f"include_{recommendation.pk}") == "on"
        raw_price = request.POST.get(f"price_{recommendation.pk}", "").strip()
        try:
            from decimal import Decimal, InvalidOperation
            final_price = Decimal(raw_price) if raw_price else recommendation.price
        except (InvalidOperation, ValueError):
            final_price = recommendation.price
        DeliveryMenuPlanItem.objects.create(plan=plan, recommendation=recommendation, included=included, final_price=final_price, position=position)
    messages.success(request, "Your delivery menu plan is saved.")
    return redirect("app-delivery")
