"""Acquisition run orchestration.

A run is a set of AcquisitionTasks. Each task starts as soon as its inputs exist; handlers add
follow-up tasks (e.g. a finished crawl adds a menu task). There is no fixed stage order.
"""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.ai_engine.services.gateway import AIProviderUnavailable, BackgroundResponseFailed
from apps.integrations.services.policies import DataPolicyBlocked
from apps.integrations.services.places import IntegrationNotConfigured
from apps.integrations.services.provider_errors import BLOCKING_PHRASES, ProviderError, bounded_text, error_from_exception
from apps.market_data.models import AcquisitionRun, AcquisitionTask, ExtractedMenu
from apps.market_data.services import dispatch
from apps.market_data.services.outcomes import Done, StopTask, Wait
from apps.market_data.services.venues import ensure_subject_venue, needs_details, region_for

Kind = AcquisitionTask.Kind
Status = AcquisitionTask.Status

PROVIDER_FOR_KIND = {
    Kind.DISCOVER: "openai", Kind.RESOLVE: "google_places", Kind.DETAILS: "google_places",
    Kind.REVIEWS: "outscraper", Kind.CRAWL: "firecrawl", Kind.MENU: "openai",
    Kind.SEARCH: "serpapi", Kind.REGION: "serpapi", Kind.REGION_PROFILE: "openai",
    Kind.YELP: "outscraper", Kind.TRIPADVISOR: "outscraper",  # removed lanes; kept so older tasks still resolve
}


def _handlers():
    from apps.market_data.services import competitors, crawl, menus, regional, reviews, search

    return {
        Kind.DISCOVER: competitors.run_discover, Kind.RESOLVE: competitors.run_resolve,
        Kind.DETAILS: competitors.run_details, Kind.REVIEWS: reviews.run_reviews,
        Kind.CRAWL: crawl.run_crawl, Kind.MENU: menus.run_menu,
        Kind.SEARCH: search.run_venue_search, Kind.REGION: search.run_region_search,
        Kind.REGION_PROFILE: regional.run_region_profile, Kind.YELP: _removed_lane, Kind.TRIPADVISOR: _removed_lane,
    }


def _removed_lane(task):
    """Yelp and Tripadvisor collection was removed (Outscraper requests stalled; data not trusted). Older tasks skip."""
    if task.remote_job_id:
        task.remote_job_id = ""
        task.save(update_fields=["remote_job_id"])
    return Done(Status.SKIPPED, "Yelp and Tripadvisor are no longer collected.")


def _setting(name):
    return settings.MARKET_DATA[name]


# ----- starting a run -----

def _run_budget(budget):
    if budget is not None:
        return Decimal(str(budget))
    try:
        return Decimal(_setting("RUN_BUDGET_USD")) if _setting("RUN_BUDGET_USD") else None
    except InvalidOperation:
        return None


def active_run(restaurant):
    return AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.FULL, status=AcquisitionRun.Status.RUNNING).first()


def owner_runs_left(organization):
    """Owner-started analyses still allowed in the last 30 days (staff-started runs don't count)."""
    since = timezone.now() - timedelta(days=30)
    used = AcquisitionRun.objects.filter(organization=organization, kind=AcquisitionRun.Kind.FULL, owner_review=True,
                                         started_at__gte=since).count()
    return max(0, _setting("OWNER_RUNS_PER_30_DAYS") - used)


def start_run(restaurant, *, user=None, force_refresh=False, budget_usd=None, owner_review=False):
    """Start (or return the active) acquisition run for an owner's restaurant."""
    active = active_run(restaurant)
    if active:
        return active
    with transaction.atomic():
        venue = ensure_subject_venue(restaurant)
        run = AcquisitionRun.objects.create(
            organization=restaurant.organization, restaurant=restaurant, subject=venue, initiated_by=user,
            force_refresh=force_refresh, budget_usd=_run_budget(budget_usd), owner_review=owner_review,
        )
        add_task(run, Kind.DISCOVER, priority=5)
        add_task(run, Kind.CRAWL, venue=venue, priority=10)
        add_task(run, Kind.REVIEWS, venue=venue, priority=20)
        add_task(run, Kind.SEARCH, venue=venue, priority=30)
        if needs_details(venue):
            add_task(run, Kind.DETAILS, venue=venue, priority=15)
        region = region_for(venue)
        if region:
            add_task(run, Kind.REGION, region=region, priority=40)
            add_task(run, Kind.REGION_PROFILE, region=region, priority=8)
    return run


def active_price_run(restaurant):
    """The price run in progress. One that started over `PRICE_RUN_STALE_HOURS` ago (default 6) is treated as dead, so a lost job never blocks new checks."""
    cutoff = timezone.now() - timezone.timedelta(hours=settings.MARKET_DATA.get("PRICE_RUN_STALE_HOURS", 6))
    return AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.PRICE, status=AcquisitionRun.Status.RUNNING, started_at__gte=cutoff).first()


def price_check_plan(restaurant):
    """What a menu price check would do and spend at most, with no calls. Used by the dry run."""
    from apps.market_data.services import dish_search
    from apps.market_data.services.competitors import MENU_PROMPT_VERSION, _cached_set, discovery_radii_miles, sweep_plan, sweep_strategy, sweep_version

    venue = ensure_subject_venue(restaurant)
    limit = _setting("PRICE_CHECK_MAX_COMPETITORS")
    ai = _setting("PRICE_CHECK_AI_SEARCH") or _setting("PRICE_CHECK_DISH_SEARCH")
    queries, tiles = sweep_plan(venue)
    strategy = sweep_strategy()
    sweep_cached = bool(_cached_set(venue, sweep_version(strategy)))
    ai_calls = 0
    if ai:
        groups = dish_search.dish_groups(venue) if _setting("PRICE_CHECK_DISH_SEARCH") else []
        ai_calls = 0 if _cached_set(venue, dish_search.DISH_VERSION if groups else MENU_PROMPT_VERSION) else (len(groups) or 1)
    initial_queries = queries[:_setting("PRICE_CHECK_DISCOVERY_MAX_QUERIES")] if strategy == "adaptive" else queries
    pages = 1 if strategy == "adaptive" else _setting("PRICE_CHECK_SWEEP_PAGES")
    request_shape = len(initial_queries) * (len(discovery_radii_miles()) if strategy == "staged" else max(len(tiles), 1)) * pages
    initial_requests = min(_setting("PRICE_CHECK_SWEEP_REQUESTS"), request_shape)
    return {
        "subject": venue.name, "website": venue.website or None, "competitor_limit": limit,
        "discovery_calls": ai_calls, "ai_search": "on" if ai else "off (Google finds the rivals)",
        "google_sweep": {
            "strategy": strategy,
            "radii_miles": list(discovery_radii_miles()) if strategy == "staged" else [],
            "queries": initial_queries,
            "tiles": len(tiles),
            "initial_requests_at_most": 0 if sweep_cached else initial_requests,
            "requests_at_most": 0 if sweep_cached else (_setting("PRICE_CHECK_SWEEP_REQUESTS") if strategy == "adaptive" else initial_requests),
            "fallback_below": _setting("PRICE_CHECK_DISCOVERY_FALLBACK_MIN") if strategy == "adaptive" else None,
            "cached": sweep_cached, "menu_reads_queued_for": _setting("PRICE_CHECK_SWEEP_MAX"),
        },
        "model_matching": __import__("apps.price_check.llm_match", fromlist=["plan"]).plan(restaurant),
        "place_lookups_at_most": limit + 1,
        "menu_reads_at_most": limit + 1, "menu_reads_note": "one AI read per venue whose menu pages changed; unchanged menus are reused",
        "crawl_note": "free plain fetch first; Firecrawl only for sites where it finds no menu; a site-specific block is abandoned after two attempts",
        "skipped": "reviews, search results, social, regional research, dish tagging, analysis calls",
    }


def start_price_check(restaurant, *, user=None, force_refresh=False, budget_usd=None, recrawl=False, preview_venue=None):
    """Start (or return the active) menu price check: find competitors, then read their menus. Nothing else is collected."""
    active = active_price_run(restaurant)
    if active:
        return active
    with transaction.atomic():
        venue = preview_venue or ensure_subject_venue(restaurant)
        run = AcquisitionRun.objects.create(
            organization=restaurant.organization, restaurant=restaurant, subject=venue, initiated_by=user, kind=AcquisitionRun.Kind.PRICE,
            force_refresh=force_refresh, recrawl=recrawl, budget_usd=_run_budget(budget_usd),
        )
        add_task(run, Kind.DISCOVER, priority=5)
        add_task(run, Kind.CRAWL, venue=venue, priority=10)
        if needs_details(venue):
            add_task(run, Kind.DETAILS, venue=venue, priority=15)
    return run


def start_region_research(restaurant, *, user=None):
    """Background local research for a newly onboarded restaurant: one regional profile, reused by every tool.
    Returns the run, or None when there's nothing to do (no Google place or town yet, or research already fresh/running)."""
    from apps.market_data.services.regional import has_fresh_profile

    try:
        venue = ensure_subject_venue(restaurant)
    except ValueError:
        return None
    region = region_for(venue)
    if region is None or has_fresh_profile(region):
        return None
    if AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.REGION, status=AcquisitionRun.Status.RUNNING).exists():
        return None
    run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=venue, initiated_by=user,
                                        kind=AcquisitionRun.Kind.REGION, budget_usd=_run_budget(None))
    add_task(run, Kind.REGION_PROFILE, region=region, priority=8)
    return run


def start_menu_prep(restaurant, *, user=None):
    """Background prep at signup so the free tools can prefill from the restaurant's own website menu.

    Free plain-HTTP fetch only (never Firecrawl), then one capped menu extraction that is cached by input hash.
    Returns the run, or None when the restaurant already has a menu, a prep is running, one ran in the last 30 days, or there is no website."""
    try:
        venue = ensure_subject_venue(restaurant)
    except ValueError:
        return None
    if not venue.website or ExtractedMenu.current_for(venue, usable_only=True):
        return None
    recent = timezone.now() - timedelta(days=30)
    if AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.PREP).filter(
            Q(status=AcquisitionRun.Status.RUNNING) | Q(started_at__gte=recent)).exists():
        return None
    run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=venue, initiated_by=user,
                                        kind=AcquisitionRun.Kind.PREP, budget_usd=_run_budget(None))
    add_task(run, Kind.CRAWL, venue=venue, priority=9)
    return run


def start_owner_menu_run(restaurant, *, user=None):
    """A finished, task-less PREP run that holds one owner menu upload (files + the read job), so uploads work outside a report.
    Raises ValueError when the restaurant has no Google place yet."""
    venue = ensure_subject_venue(restaurant)
    return AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=venue, initiated_by=user,
                                         kind=AcquisitionRun.Kind.PREP, status=AcquisitionRun.Status.COMPLETE, finished_at=timezone.now(),
                                         budget_usd=_run_budget(None))


def confirm_competitors(run, keep_venue_ids, *, user=None):
    """The owner confirmed the list: remember what they left out, then start collecting data on the rest."""
    from apps.market_data.models import CompetitorChoice
    from apps.market_data.services.competitors import _queue_competitor_lanes, review_candidates

    if not run.awaiting_review:
        return 0
    candidates = review_candidates(run)
    keep = {int(pk) for pk in keep_venue_ids if str(pk).isdigit()}
    kept = 0
    with transaction.atomic():
        for rank, (venue, _) in enumerate(candidates, 1):
            if venue.pk in keep:
                kept += 1
                _queue_competitor_lanes(run, venue, rank)
            else:
                CompetitorChoice.objects.update_or_create(restaurant=run.restaurant, venue=venue,
                                                          defaults={"choice": CompetitorChoice.Choice.EXCLUDE, "created_by": user})
        run.confirmed_at = timezone.now()
        run.save(update_fields=["confirmed_at"])
    refresh_run(run)
    return kept


def add_task(run, kind, *, venue=None, region=None, priority=100, delay_seconds=0):
    """Create a task once per (run, kind, venue) and queue it. Returns the task."""
    if region is not None:
        task = AcquisitionTask.objects.filter(run=run, kind=kind, region=region).first()
        created = task is None
        if created:
            task = AcquisitionTask.objects.create(run=run, kind=kind, region=region, priority=priority)
    else:
        task, created = AcquisitionTask.objects.get_or_create(run=run, kind=kind, venue=venue, defaults={"priority": priority})
    if created:
        dispatch.enqueue(task, delay_seconds)
    return task


# ----- executing one task -----

@contextmanager
def _task_lock(task_id):
    """Session-level advisory lock so two workers never run the same task at once."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s, %s)", [7301, task_id])
        acquired = cursor.fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s, %s)", [7301, task_id])


def known_spend(run):
    return run.tasks.aggregate(total=Sum("estimated_cost_usd"))["total"] or Decimal("0")


def _budget_problem(run):
    if run.budget_usd is None:
        if settings.APPERTIVO_INTERNAL_TOOL_MODE:
            return ""
        return "A run budget is required before paid requests (set MARKET_DATA_RUN_BUDGET_USD)."
    if known_spend(run) >= run.budget_usd:
        return f"Run budget of ${run.budget_usd} reached."
    return ""


def execute_task(task_id):
    with _task_lock(task_id) as acquired:
        if not acquired:
            return  # another worker is running it; it will reschedule itself if needed
        task = AcquisitionTask.objects.select_related("run", "venue", "region").filter(pk=task_id).first()
        if task is None or task.is_terminal:
            return
        run = task.run
        provider = PROVIDER_FOR_KIND[task.kind]
        # A crawl still tries the free fetch when Firecrawl is blocked; run_crawl skips cleanly if that is not enough.
        free_crawl_runs = task.kind == Kind.CRAWL and _setting("FREE_CRAWL")
        if provider in (run.blocked_providers or []) and not free_crawl_runs:
            _finish(task, Status.BLOCKED, f"Stopped: {run.blocked_reason}")
            return refresh_run(run)
        # Work already started remotely (a running crawl or search) is paid for; let it finish collecting.
        budget_problem = "" if task.remote_job_id else _budget_problem(run)
        if budget_problem:
            _block(task, provider, budget_problem, all_providers=True)
            return refresh_run(run)
        task.status = Status.RUNNING
        task.started_at = task.started_at or timezone.now()
        task.save(update_fields=["status", "started_at"])
        try:
            outcome = _handlers()[task.kind](task)
        except Exception as exc:  # classified below; nothing is swallowed silently
            _handle_error(task, exc)
        else:
            _apply_outcome(task, outcome)
        refresh_run(AcquisitionRun.objects.get(pk=run.pk))


def _apply_outcome(task, outcome):
    if isinstance(outcome, Wait):
        task.status = Status.WAITING
        task.detail = bounded_text(outcome.detail, 300)
        task.next_check_at = timezone.now() + timedelta(seconds=outcome.seconds)
        task.save()
        dispatch.enqueue(task, outcome.seconds)
        return
    _finish(task, outcome.status, outcome.detail)


def _finish(task, status, detail="", error=""):
    task.status = status
    task.detail = bounded_text(detail, 300)
    if error:
        task.error = bounded_text(error, 1000)
    task.finished_at = timezone.now()
    task.next_check_at = None
    task.save()


def _classify(exc):
    """Return ("retry", seconds) | ("block", reason) | ("fail", reason)."""
    if isinstance(exc, (IntegrationNotConfigured, DataPolicyBlocked, AIProviderUnavailable)):
        return "block", str(exc)
    if isinstance(exc, StopTask):
        return "fail", str(exc)
    if isinstance(exc, BackgroundResponseFailed):
        if any(phrase in str(exc).lower() for phrase in BLOCKING_PHRASES):
            return "block", str(exc)
        return ("retry", None) if exc.status in {"failed", "incomplete", "cancelled"} else ("fail", str(exc))
    if isinstance(exc, ValueError) and not isinstance(exc, ProviderError):
        return "fail", str(exc)
    error = exc if isinstance(exc, ProviderError) else error_from_exception("provider", exc)
    if error.blocking:
        return "block", str(error)
    if error.retryable:
        return "retry", error.retry_after
    return "fail", str(error)


def _block(task, provider, reason, *, all_providers=False):
    run = AcquisitionRun.objects.get(pk=task.run_id)
    blocked = set(run.blocked_providers or [])
    blocked.update(PROVIDER_FOR_KIND.values() if all_providers else {provider})
    run.blocked_providers = sorted(blocked)
    run.blocked_reason = run.blocked_reason or bounded_text(reason, 500)
    run.save(update_fields=["blocked_providers", "blocked_reason"])
    _finish(task, Status.BLOCKED, "Stopped: provider account or configuration needs attention.", error=reason)
    # Queued tasks for the same provider stop the next time they run; queued/waiting ones are flagged now.
    for other in run.tasks.exclude(pk=task.pk).filter(status__in=[Status.QUEUED, Status.WAITING]):
        if all_providers or PROVIDER_FOR_KIND[other.kind] == provider:
            dispatch.enqueue(other, 0)


def _handle_error(task, exc):
    action, value = _classify(exc)
    message = bounded_text(str(exc), 1000)
    if action == "block":
        _block(task, PROVIDER_FOR_KIND[task.kind], value)
        return
    if action == "retry":
        task.attempts += 1
        if task.attempts >= _setting("MAX_ATTEMPTS"):
            _finish(task, Status.FAILED, f"Gave up after {task.attempts} attempts.", error=message)
            return
        delay = value or min(_setting("RETRY_BASE_SECONDS") * (2 ** (task.attempts - 1)), _setting("RETRY_MAX_SECONDS"))
        task.status = Status.QUEUED
        task.error = message
        task.detail = f"Retrying in {delay}s (attempt {task.attempts + 1})."
        task.next_check_at = timezone.now() + timedelta(seconds=delay)
        task.save()
        dispatch.enqueue(task, delay)
        return
    _finish(task, Status.FAILED, "Failed; recorded as a data gap.", error=message)


# Providers whose loss leaves a usable (partial) report: websites feed menus, but reviews, places and the owner's own menu do not depend on them.
OPTIONAL_PROVIDERS = {"firecrawl"}


# ----- run status -----

def refresh_run(run):
    tasks = list(run.tasks.all())
    if any(not task.is_terminal for task in tasks) or run.awaiting_review:
        if run.status != AcquisitionRun.Status.RUNNING:
            run.status, run.finished_at = AcquisitionRun.Status.RUNNING, None
            run.save(update_fields=["status", "finished_at"])
        return run
    if set(run.blocked_providers or []) - OPTIONAL_PROVIDERS:
        status = AcquisitionRun.Status.BLOCKED
    elif run.blocked_providers or any(task.status in (Status.FAILED, Status.BLOCKED) for task in tasks):  # an optional provider (website crawl) was down: a partial report
        status = AcquisitionRun.Status.PARTIAL
    elif any(task.status == Status.FAILED for task in tasks):
        status = AcquisitionRun.Status.PARTIAL
    else:
        status = AcquisitionRun.Status.COMPLETE
    if run.status != status or not run.finished_at:
        run.status, run.finished_at = status, timezone.now()
        run.save(update_fields=["status", "finished_at"])
    if run.kind == AcquisitionRun.Kind.PRICE and status in (AcquisitionRun.Status.COMPLETE, AcquisitionRun.Status.PARTIAL):
        _start_price_matching(run)
    if run.owner_review and not run.notified_at:
        if status != AcquisitionRun.Status.BLOCKED and _queue_report_chain(run):
            return run  # the chain emails the owner when the findings are written
        notify_owner(run)
    return run


def _start_price_matching(run):
    """A finished menu price check queues the one capped model pass that picks matching dishes (identical menus reuse the saved answer). Never raises."""
    if settings.MARKET_DATA.get("DISPATCH") == "inline":
        return
    try:
        from apps.price_check import llm_match

        llm_match.start(run.restaurant, user=run.initiated_by)
    except Exception as error:
        from apps.activity.errors import report_error

        report_error(error, "price_check.start_matching", run=run.pk)


def _queue_report_chain(run):
    """Called when an owner run finishes collecting. Returns True when the report chain (or the menu request) now owns the owner email.
    False when the chain is off or this is an inline test run."""
    from apps.market_data.services.menu_upload import menu_is_weak

    if not settings.REPORT_CHAIN["ENABLED"] or settings.MARKET_DATA.get("DISPATCH") == "inline" or run.report_stage:
        return False
    if menu_is_weak(run.subject):
        run.report_stage = "needs_menu"
        run.report_stage_at = timezone.now()
        run.save(update_fields=["report_stage", "report_stage_at"])
        notify_owner(run, needs_menu=True)
        return True
    queue_report_chain(run)
    return True


def queue_report_chain(run):
    """Mark the run queued and hand it to the chain job, plus two later watchdog jobs that resume it if a restart killed it."""
    run.report_stage, run.report_stage_at = "queued", timezone.now()
    run.save(update_fields=["report_stage", "report_stage_at"])

    def defer():
        from procrastinate.contrib.django import app

        app.configure_task("workspace.build_report", queue="openai").defer(run_id=run.pk)
        for minutes in (20, 60):
            app.configure_task("workspace.build_report", queue="openai", schedule_in={"minutes": minutes}).defer(run_id=run.pk)

    transaction.on_commit(defer)


def finish_menu_upload(run_id):
    """Job body: read the owner's uploaded files, then let the report chain go ahead (it uses the new menu if one was read)."""
    from apps.market_data.services.menu_upload import process_uploads

    run = AcquisitionRun.objects.select_related("subject").get(pk=run_id)
    try:
        menu = process_uploads(run)
        if menu is not None and run.kind == AcquisitionRun.Kind.PREP:
            _start_price_matching(run)  # a menu the owner gave for a restaurant they added joins their price comparison
    finally:
        run.refresh_from_db()
        if run.report_stage == "needs_menu":
            has_failed = run.menu_uploads.filter(status="failed").exists() and not run.menu_uploads.filter(status="processed").exists()
            if has_failed:
                return  # the owner sees what went wrong and can try again or continue without it
            queue_report_chain(run)


def notify_list_ready(run):
    """Email the owner that the competitor list is ready to check, once, and schedule one reminder a day later. Never raises."""
    from apps.accounts.emails import send_templated_email

    if not run.owner_review or run.list_ready_notified_at or not run.initiated_by or not run.initiated_by.email:
        return
    run.list_ready_notified_at = timezone.now()
    run.save(update_fields=["list_ready_notified_at"])
    send_templated_email(run.initiated_by.email, "Check your competitor list", "competitive_list",
                         {"restaurant": run.subject.name, "reminder": False, "app_url": f"{settings.SITE_URL}/app/competitive-analysis/"})
    if settings.MARKET_DATA.get("DISPATCH") != "inline":
        def defer():
            from procrastinate.contrib.django import app

            app.configure_task("market_data.remind_competitor_list", queue="default", schedule_in={"hours": settings.MARKET_DATA.get("LIST_REMINDER_HOURS", 24)}).defer(run_id=run.pk)

        transaction.on_commit(defer)


def remind_competitor_list(run_id):
    """One reminder if the owner still has not confirmed the list. Never raises."""
    from apps.accounts.emails import send_templated_email

    run = AcquisitionRun.objects.select_related("initiated_by", "subject").filter(pk=run_id).first()
    if run is None or not run.awaiting_review or run.list_reminded_at or not run.initiated_by or not run.initiated_by.email:
        return False
    run.list_reminded_at = timezone.now()
    run.save(update_fields=["list_reminded_at"])
    return send_templated_email(run.initiated_by.email, "Your competitor list is waiting", "competitive_list",
                                {"restaurant": run.subject.name, "reminder": True, "app_url": f"{settings.SITE_URL}/app/competitive-analysis/"})


def notify_owner(run, *, needs_menu=False, findings_ready=False):
    """Email the owner who started the analysis that it finished. Never raises."""
    from apps.accounts.emails import send_templated_email

    run.notified_at = timezone.now()
    run.save(update_fields=["notified_at"])
    if run.initiated_by and run.initiated_by.email:
        ready = run.status in (AcquisitionRun.Status.COMPLETE, AcquisitionRun.Status.PARTIAL)
        send_templated_email(run.initiated_by.email, ("Your standout findings are ready" if findings_ready else "Your competitive analysis is ready") if ready else "Your competitive analysis needs attention",
                             "competitive_ready", {"ready": ready, "needs_menu": needs_menu, "findings_ready": findings_ready, "restaurant": run.subject.name,
                                                   "app_url": f"{settings.SITE_URL}/app/competitive-analysis/"})


def run_summary(run):
    """Plain-dict progress view used by the status endpoint and the management command."""
    tasks = run.tasks.select_related("venue", "region").order_by("priority", "pk")
    spend = known_spend(run)
    return {
        "run_id": run.pk,
        "status": run.status,
        "subject": run.subject.name,
        "blocked_reason": run.blocked_reason,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "estimated_cost_usd": str(spend),
        "cost_includes_unknown": tasks.filter(cost_unknown=True).exists(),
        "counts": {status: tasks.filter(status=status).count() for status in Status.values if tasks.filter(status=status).exists()},
        "tasks": [{
            "id": task.pk, "kind": task.kind, "target": str(task.venue or task.region or ""), "status": task.status,
            "attempts": task.attempts, "detail": task.detail, "error": task.error[:300],
            "estimated_cost_usd": str(task.estimated_cost_usd) if task.estimated_cost_usd is not None else None,
        } for task in tasks],
    }
