"""Staff toolbar for the signed-in app: one-click versions of the admin operations, shown only to staff.

Views only parse the request and check staff access; the work is done by the analysis and acquisition services.
Paid actions are capped and say what they will queue; free ones run immediately. Nothing here is reachable by owners.
"""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from django.db import transaction

from apps.market_data.services import backfill as review_backfill
from apps.market_data.services.runner import start_run
from apps.menu_analysis.services import ai_resolve, dispatch as menu_dispatch, resolve
from apps.market_synthesis.services import dispatch as synthesis_dispatch, runner as synthesis_runner
from apps.review_analysis.models import ReviewAnalysisRun
from apps.review_analysis.services import dispatch as review_dispatch, runner as review_runner

from .report_chain import match_menus, menu_ai_plan, review_plan  # shared with the automatic report chain
from .services import is_staff_preview, primary_restaurant, preview_prospects, preview_restaurants


def staff_bar(request):
    """Template context for the toolbar; empty for everyone but staff on /app/ pages."""
    user = getattr(request, "user", None)
    if not (user and user.is_authenticated and user.is_staff and request.path.startswith("/app/")):
        return {}
    restaurant = primary_restaurant(user)
    preview = request.session.pop("staff_preview", None)  # shown once, in a modal, so it does not vanish like a toast
    bar = {
        "preview": preview,
        "preview_active": bool(getattr(user, "_staff_preview_restaurant", None)),
        "accounts": list(preview_restaurants(user)),
        "prospects": list(preview_prospects(user)),
        "restaurant": restaurant.name if restaurant else None,
        "restaurant_id": restaurant.pk if restaurant else None,
        "venue_id": None,
        "competitors": 0,
        "latest_run": None,
    }
    if restaurant and restaurant.venue_id:
        bar["venue_id"] = restaurant.venue_id
        bar["competitors"] = len(review_runner.competitors_for_restaurant(restaurant))
        bar["latest_run"] = ReviewAnalysisRun.objects.filter(subject_id=restaurant.venue_id).order_by("-created_at").first()
    return {"staff_bar": bar}


def _show_preview(request, title, lines):
    request.session["staff_preview"] = {"title": title, "lines": lines}


def _venues(restaurant):
    """(subject, competitors) for the restaurant, or (None, []) when it has no linked venue yet."""
    subject = restaurant.venue if restaurant else None
    return subject, (review_runner.competitors_for_restaurant(restaurant) if subject else [])


def _need_venue(request, restaurant):
    subject, competitors = _venues(restaurant)
    if subject is None:
        messages.error(request, "This restaurant has no linked venue yet. Use Refresh data first.")
        return restaurant, None, []
    return restaurant, subject, competitors


def _queue_menu_ai(request, venues):
    calls, needing = menu_ai_plan(venues)
    cap = settings.MENU_ANALYSIS_MAX_AI_CALLS
    if not calls:
        messages.info(request, "Menu AI pass: nothing needs it.")
    elif calls > cap:
        messages.error(request, f"Menu AI pass not queued: it needs {calls} calls across {len(needing)} menus; the limit is {cap}.")
    else:
        for venue in needing:
            menu_dispatch.start_ai(venue)
        messages.success(request, f"Menu AI pass queued: up to {calls} call(s) for {len(needing)} menu(s).")


def _queue_review_analysis(request, user, restaurant, subject, competitors):
    if not competitors:
        messages.error(request, "Review analysis not started: no competitors yet. Refresh data first.")
        return
    plan = review_plan(subject, competitors)
    if plan["planned_ai_calls"] > plan["call_cap"]:
        messages.error(request, f"Review analysis not started: {plan['planned_ai_calls']} AI calls planned; the limit is {plan['call_cap']}.")
        return
    run = review_runner.create_run(subject, competitors, organization=restaurant.organization, user=user)
    review_dispatch.start(run)
    messages.success(request, f"Review analysis queued: up to {plan['planned_ai_calls']} AI call(s), {len(competitors)} competitors.")


def staff_only(view):
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise Http404
        if request.method != "GET" and is_staff_preview(request):
            messages.info(request, "Prospect previews are read-only. Exit preview mode to make changes.")
            return redirect(request.META.get("HTTP_REFERER") or reverse("app-overview"))
        return view(request, *args, **kwargs)

    wrapped.__name__ = view.__name__
    return wrapped


def perform(request, restaurant, name):
    """Run one staff operation for `restaurant` (used by the staff console and the legacy /app/staff/ endpoint).
    Reports through Django messages or the one-time preview modal; never raises for ordinary refusals."""
    restaurant, subject, competitors = _need_venue(request, restaurant) if name != "refresh" else (restaurant, None, [])
    venues = [subject, *competitors] if subject else []
    if name == "refresh":
        if restaurant is None:
            messages.error(request, "No restaurant on this account.")
        else:
            run = start_run(restaurant, user=request.user, force_refresh="force" in request.POST)
            messages.success(request, f"Data refresh {'started' if run.status in ('pending', 'running') else 'is ' + run.status} (this makes paid provider requests).")
    elif subject is None:
        pass
    elif name == "preview":
        calls, needing = menu_ai_plan(venues)
        plan = review_plan(subject, competitors) if competitors else None
        _show_preview(request, "Preview: no calls were made", [
            f"{len(competitors)} competitors.",
            f"Menu AI pass: {calls} call(s) for {len(needing)} menu(s), limit {settings.MENU_ANALYSIS_MAX_AI_CALLS}.",
            f"Review analysis: {plan['planned_ai_calls']} call(s), limit {plan['call_cap']}." if plan else "Review analysis: no competitors yet.",
            "Review backfill: 1 paid request for reviews with text from " + f"{review_backfill.plan(subject)['start']}, cap {review_backfill.plan(subject)['review_cap']} reviews ({review_backfill.plan(subject)['stored_in_window']} stored in that window)."])
    elif name == "backfill-reviews":
        info = review_backfill.plan(subject)
        if info["blocked"]:
            messages.error(request, "Review backfill not started: a request for this restaurant was sent in the last 15 minutes.")
        else:
            def defer():
                from apps.market_data.tasks import backfill_reviews

                backfill_reviews.defer(venue_id=subject.pk)

            transaction.on_commit(defer)
            messages.success(request, f"Review backfill queued: 1 paid Outscraper request for reviews with text from {info['start']} to {info['end']}, capped at {info['review_cap']} reviews "
                                      f"({info['stored_in_window']} already stored in that window). It takes a few minutes; reload the Full-context preview afterwards to see the new counts.")
    elif name == "match":
        done, matched, left = match_menus(venues)
        messages.success(request, f"Menus matched (free): {done} menu(s), {matched} dishes fully matched, {left} still need work.")
    elif name == "menu-ai":
        _queue_menu_ai(request, venues)
    elif name == "synthesis-preview":
        info = synthesis_runner.plan(subject, competitors, organization=restaurant.organization)
        other = synthesis_runner.plan(subject, competitors, provider=synthesis_runner.compare_settings()[0], model=synthesis_runner.compare_settings()[1], organization=restaurant.organization)
        _show_preview(request, "Full-context pack: no calls were made", [
            f"About {info['approx_input_tokens']:,} tokens (limit {info['token_cap']:,}); estimate only, the real count is saved after a call.",
            *[f"{n.split(' ', 1)[1].capitalize()}: {v['rows']:,} rows, about {v['approx_tokens']:,} tokens" for n, v in info["sections"].items()],
            f"Planned AI calls: {info['planned_ai_calls']}" + (" (identical pack already analyzed)" if info["already_analyzed"] else ""),
            f"Main model: {info['provider']} / {info['model']}",
            f"Comparison model: {other['provider']} / {other['model']}" + (" (identical pack already analyzed)" if other["already_analyzed"] else "")])
    elif name in ("synthesis", "synthesis-compare", "synthesis-open"):
        provider, model = synthesis_runner.compare_settings() if name == "synthesis-compare" else (None, None)
        open_prompt = name == "synthesis-open"
        info = synthesis_runner.plan(subject, competitors, provider=provider, model=model, open_prompt=open_prompt, organization=restaurant.organization)
        if not competitors:
            messages.error(request, "Full-context run not started: no competitors yet.")
        elif not info["within_cap"]:
            messages.error(request, f"Full-context run not started: about {info['approx_input_tokens']:,} tokens; the limit is {info['token_cap']:,}.")
        else:
            synthesis_dispatch.start(synthesis_runner.create_run(subject, competitors, organization=restaurant.organization, user=request.user, provider=provider, model=model, open_prompt=open_prompt))
            messages.success(request, f"Full-context run queued on {info['provider']}: {info['planned_ai_calls']} AI call, about {info['approx_input_tokens']:,} tokens. Results appear in Django admin under Market synthesis.")
    elif name == "reviews":
        _queue_review_analysis(request, request.user, restaurant, subject, competitors)
    elif name == "all":
        done, matched, left = match_menus(venues)
        messages.success(request, f"Menus matched (free): {done} menu(s), {matched} dishes matched, {left} still need work.")
        _queue_menu_ai(request, venues)
        _queue_review_analysis(request, request.user, restaurant, subject, competitors)
    else:
        raise Http404


@staff_only
@require_POST
def action(request, name):
    perform(request, primary_restaurant(request.user), name)
    return redirect(request.POST.get("next") if (request.POST.get("next") or "").startswith("/app/") else reverse("app-overview"))
