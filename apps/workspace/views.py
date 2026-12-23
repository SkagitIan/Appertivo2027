from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from django.urls import reverse
from django.utils import timezone

from apps.accounts.ratelimit import rate_limit
from .access import owner_app
from .menu_source import restaurant_menu
from django.utils.http import url_has_allowed_host_and_scheme
from . import data_check
from .feedback import record as record_feedback
from .models import Feedback
from .forms import RestaurantForm, SettingsForm
from .navigation import nav_context
from .scorecard import report_badge
from .services import can_preview_prospects, foundation_status, load_foundation, primary_restaurant, preview_restaurant_for_user, recent_activity, tool_statuses
from .tool_catalog import SOON_PAGES, TOOLS


def _context(request, active, **extra):
    restaurant = primary_restaurant(request.user)
    name = restaurant.name if restaurant else ""
    context = {
        "restaurant": restaurant,
        "restaurant_name": name or "Your restaurant",
        "avatar_initial": (name or request.user.display_name or request.user.get_username() or "A")[:1].upper(),
        **nav_context(active, request.user),
    }
    context.update(extra)
    return context


def _greeting():
    hour = timezone.localtime().hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


def _safe_app_next(request):
    target = request.POST.get("next", "")
    return target if target.startswith("/app/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}) else "app-overview"


@login_required
@require_POST
def switch_preview(request):
    if not can_preview_prospects(request.user):
        raise Http404
    restaurant = preview_restaurant_for_user(request.user, request.POST.get("restaurant_id"))
    if restaurant is None:
        messages.error(request, "That prospect workspace is not available for preview.")
        return redirect(_safe_app_next(request))
    request.session["staff_preview_restaurant_id"] = restaurant.pk
    request.session.pop("staff_preview_include_customer", None)
    request.session.modified = True
    from apps.activity.models import ActivityEvent

    ActivityEvent.objects.create(
        event_type="staff_prospect_preview_started",
        user=request.user,
        organization=restaurant.organization,
        restaurant=restaurant,
        object_type="Restaurant",
        object_id=str(restaurant.pk),
    )
    messages.success(request, f"Now previewing {restaurant.name}. This workspace is read-only.")
    return redirect(_safe_app_next(request))


@login_required
@require_POST
def switch_customer_preview(request):
    """Open one known customer workspace read-only from the staff console."""
    if not can_preview_prospects(request.user):
        raise Http404
    restaurant = preview_restaurant_for_user(request.user, request.POST.get("restaurant_id"), include_customer=True)
    if restaurant is None:
        messages.error(request, "That workspace is not available for preview.")
        return redirect("staff-home")
    request.session["staff_preview_restaurant_id"] = restaurant.pk
    request.session["staff_preview_include_customer"] = True
    request.session.modified = True
    from apps.activity.models import ActivityEvent

    ActivityEvent.objects.create(
        event_type="staff_customer_preview_started",
        user=request.user,
        organization=restaurant.organization,
        restaurant=restaurant,
        object_type="Restaurant",
        object_id=str(restaurant.pk),
    )
    messages.success(request, f"Now previewing {restaurant.name}. This workspace is read-only.")
    return redirect(_safe_app_next(request))


@login_required
@require_POST
def exit_preview(request):
    if not can_preview_prospects(request.user):
        raise Http404
    restaurant = getattr(request.user, "_staff_preview_restaurant", None)
    if restaurant is not None:
        from apps.activity.models import ActivityEvent

        ActivityEvent.objects.create(
            event_type="staff_prospect_preview_ended",
            user=request.user,
            organization=restaurant.organization,
            restaurant=restaurant,
            object_type="Restaurant",
            object_id=str(restaurant.pk),
        )
    request.session.pop("staff_preview_restaurant_id", None)
    request.session.pop("staff_preview_include_customer", None)
    request.session.modified = True
    messages.success(request, "Exited prospect preview.")
    return redirect(_safe_app_next(request))


@owner_app
def overview(request):
    """Appertivo is the one product owners see: one full-color card. Staff also see the other built tools below it."""
    if settings.STAFF_ONLY_TOOLS and not request.user.is_staff:
        return redirect("app-pricecheck")
    first_name = (request.user.display_name.split() or [""])[0]
    restaurant = primary_restaurant(request.user)
    tools = []
    if request.user.is_staff or not settings.STAFF_ONLY_TOOLS:
        picked = tool_statuses(restaurant.organization) if restaurant else {}
        tools = [{**tool, "url": reverse(tool["url_name"], args=[] if tool["available"] else [tool["key"]]), "on_list": tool["key"] in picked}
                 for tool in TOOLS if tool["key"] != "pricecheck"]
        badge = report_badge(restaurant)
        for tool in tools:
            if tool["key"] == "competitive" and badge:
                tool.update(badge=badge, description=badge["line"], cta=badge["cta"])
        _flag_missing_data(tools, restaurant, badge)
    from apps.price_check import services as price_services

    run = price_services.latest_run(restaurant) if restaurant else None
    started = bool(run and run.status in ("complete", "partial"))
    pg_label, pg_line = ("Open my menu", "See where your prices sit.") if started else ("Get started", "Find your restaurant, we read the menus, and you see your price gaps.")
    return render(request, "workspace/overview.html", _context(
        request, "overview", greeting=_greeting(), first_name=first_name, tools=tools, activity=recent_activity(restaurant), pg_label=pg_label, pg_line=pg_line))


def _flag_missing_data(tools, restaurant, badge):
    """Tell the owner on the tool card itself what a tool still needs from them. Database reads only."""
    if restaurant is None:
        return
    no_menu = not restaurant_menu(restaurant)["items"]
    no_profile = not (restaurant.address and restaurant.cuisine)
    for tool in tools:
        if not tool["available"]:
            continue
        if tool["key"] in ("specials", "delivery") and no_menu:
            tool.update(needs="menu", description="Add your menu so this starts from your real dishes and prices.",
                        cta="Add your menu", url=reverse("app-menu"))
        elif tool["key"] == "competitive" and not badge and no_profile:
            tool.update(needs="profile", description="Add your address and cuisine so we compare you with the right restaurants.",
                        cta="Complete your profile", url=reverse("app-restaurant"))
        elif tool["key"] == "competitive" and not badge and no_menu:
            tool.update(needs="menu", description="Add your menu so the report can compare your dishes and prices.",
                        cta="Add your menu", url=reverse("app-menu"))


@owner_app
@require_POST
@rate_limit("feedback", 120, 3600)
def feedback(request):
    """Thumbs up/down (and the older helpful/wrong form). Answers JSON for the thumbs script, a redirect for plain forms."""
    restaurant = primary_restaurant(request.user)
    verdict = request.POST.get("verdict")
    tool = (request.POST.get("tool") or "")[:40]
    keys = {t["key"] for t in TOOLS}
    if restaurant is None or tool not in keys or verdict not in Feedback.Verdict.values:
        raise Http404("Unknown feedback")
    thumb = verdict in (Feedback.Verdict.UP, Feedback.Verdict.DOWN)
    if thumb and not (request.POST.get("subject") or "").strip():
        raise Http404("Unknown feedback")
    if tool == "pricecheck":
        from apps.price_check.signals import rate

        rate(request.user, restaurant, request.POST.get("ref", ""), verdict)
        return JsonResponse({"ok": True, "verdict": verdict})
    record_feedback(restaurant.organization, request.user, tool=tool, verdict=verdict, area=request.POST.get("area", ""),
                    subject=request.POST.get("subject", ""), note=(request.POST.get("note") or "").strip(), ref=request.POST.get("ref") or "")
    if request.headers.get("x-requested-with") == "fetch":
        return JsonResponse({"ok": True, "verdict": verdict})
    messages.success(request, "Thanks. We read every note.")
    target = request.POST.get("next") or ""
    return redirect(target if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}) and target.startswith("/app/") else "app-overview")


@owner_app
def subscription(request):
    """The owner's plan: what they have, buttons to buy or upgrade (Stripe Checkout), and Manage plan (Stripe's customer portal: update card, cancel)."""
    from apps.billing import access
    from apps.billing.views import user_organization

    from .subscription import plans

    organization = user_organization(request.user)
    summary = access.summary(organization) if organization is not None else None
    if summary and summary["can_manage"]:
        summary["can_manage"] = access.can_manage(request.user, organization)
    return render(request, "workspace/subscription.html", _context(request, "subscription", plans=plans(), billing=summary))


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
    items = data_check.checks(restaurant) if restaurant else {}
    if items and settings.STAFF_ONLY_TOOLS and not request.user.is_staff:
        # Appertivo reads only the listing, website and menu; the other rows point at tools owners cannot open.
        items = {k: v for k, v in items.items() if k in data_check.TOOL_NEEDS["pricecheck"]}
    return render(request, "workspace/restaurant.html", _context(
        request, "restaurant", form=form, foundation=foundation_status(restaurant) if restaurant else None,
        data_items=list(items.values()), data_summary=data_check.summary(items) if items else None))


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


@owner_app
@rate_limit("account_export", 10, 3600, methods=("GET",))
def account_export(request):
    import json

    from django.http import HttpResponse

    from apps.accounts.account_data import export_account

    response = HttpResponse(json.dumps(export_account(request.user), indent=2), content_type="application/json")
    response["Content-Disposition"] = 'attachment; filename="appertivo-account-data.json"'
    return response


@owner_app
@require_POST
@rate_limit("account_delete", 5, 3600)
def account_delete(request):
    from django.contrib.auth import logout

    from apps.accounts.account_data import delete_account

    if request.user.is_staff:
        messages.error(request, "Staff accounts can't be deleted here.")
        return redirect("app-settings")
    if not request.user.check_password(request.POST.get("password", "")) or request.POST.get("confirm", "").strip().lower() != "delete":
        messages.error(request, "Enter your password and type DELETE to confirm. Nothing was deleted.")
        return redirect("app-settings")
    user = request.user
    logout(request)
    delete_account(user)
    messages.success(request, "Your account and its data have been deleted.")
    return redirect("home")


def lifecycle_unsubscribe(request, token):
    """Public, signed link from getting-started emails. GET asks, POST unsubscribes (mail scanners open links)."""
    from .lifecycle import user_from_token

    user = user_from_token(token)
    done = False
    if user and request.method == "POST":
        user.lifecycle_emails_off = True
        user.save(update_fields=["lifecycle_emails_off"])
        done = True
    response = render(request, "site/unsubscribe.html", {"user_found": user is not None, "done": done})
    response["X-Robots-Tag"] = "noindex"
    return response
