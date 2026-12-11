"""The automatic report chain: what runs after an owner's competitor data has been collected.

match menus (free) -> menu AI pass -> review analysis -> full-context synthesis (the "What stood out" cards) -> email.
Each step keeps its own cap. On top of those, `REPORT_CHAIN["MAX_TOTAL_AI_CALLS"]` limits planned AI calls across the whole chain,
and every step is skipped (with a note on the run) when it would not fit. Steps whose inputs are unchanged are not paid for again
(identical reviews, menu items and data packs are reused by the analysis apps themselves).
Runs in one background job (`workspace.build_report`), never in a web request.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, VenueReview
from apps.market_data.services import backfill
from apps.market_data.services.runner import notify_owner
from apps.market_synthesis.services import dispatch as synthesis_dispatch, runner as synthesis_runner
from apps.menu_analysis.services import ai_resolve, resolve
from apps.review_analysis.services import dispatch as review_dispatch, runner as review_runner

logger = logging.getLogger(__name__)
ACTIVE_STAGES = ("queued", "topup", "matching", "menu_ai", "reviews", "synthesis")
LOCK_KEY = 7712  # first half of the Postgres advisory lock; the second half is the run id
DEFAULTS = {"MIN_SUBJECT_REVIEWS": 30, "TOPUP_DAYS": 180, "MIN_COMPETITOR_REVIEWS": 10, "MAX_COMPETITOR_TOPUPS": 5}


def chain_setting(name):
    return settings.REPORT_CHAIN.get(name, DEFAULTS.get(name))


def match_menus(venues):
    """Free code matching for every venue with a menu. Returns (venues matched, items matched, items left over)."""
    done = matched = left = 0
    for venue in venues:
        counts = resolve.resolve_venue_menu(venue)
        if counts:
            done += 1
            matched += counts["matched"]
            left += counts["partial"] + counts["unresolved"]
    return done, matched, left


def menu_ai_plan(venues):
    """Total AI calls the menu pass would make across the venues, and the venues that need any."""
    plans = {v: ai_resolve.plan(v) for v in venues}
    needing = [v for v, p in plans.items() if p["planned_ai_calls"]]
    return sum(plans[v]["planned_ai_calls"] for v in needing), needing


def review_plan(subject, competitors):
    """Planned AI calls for a review analysis. Creates and removes a run so nothing is left behind."""
    run = review_runner.create_run(subject, competitors)
    try:
        return review_runner.plan_run(run)
    finally:
        run.delete()


def plan(restaurant):
    """Dry run: what the chain would do and spend for this restaurant. Matches menus (free); makes no paid call."""
    subject = restaurant.venue
    competitors = review_runner.competitors_for_restaurant(restaurant) if subject else []
    if subject is None or not competitors:
        return {"ready": False, "reason": "No linked venue or no competitors yet.", "steps": [], "total_ai_calls": 0, "ceiling": settings.REPORT_CHAIN["MAX_TOTAL_AI_CALLS"], "within_ceiling": True}
    match_menus([subject, *competitors])
    menu_calls, _ = menu_ai_plan([subject, *competitors])
    reviews = review_plan(subject, competitors)
    synthesis = synthesis_runner.plan(subject, competitors, open_prompt=True, organization=restaurant.organization)
    steps = [
        {"step": "Match menus", "ai_calls": 0, "note": "free, code only"},
        {"step": "Menu AI pass", "ai_calls": menu_calls, "note": f"cap {settings.MENU_ANALYSIS_MAX_AI_CALLS}"},
        {"step": "Review analysis", "ai_calls": reviews["planned_ai_calls"], "note": f"cap {reviews['call_cap']}"},
        {"step": "Synthesis", "ai_calls": synthesis["planned_ai_calls"], "note": f"about {synthesis['approx_input_tokens']:,} tokens, limit {synthesis['token_cap']:,}" + (" (identical pack already analyzed)" if synthesis["already_analyzed"] else "")},
    ]
    total = sum(s["ai_calls"] for s in steps)
    ceiling = settings.REPORT_CHAIN["MAX_TOTAL_AI_CALLS"]
    return {"ready": True, "steps": steps, "total_ai_calls": total, "ceiling": ceiling, "within_ceiling": total <= ceiling, "within_token_cap": synthesis["within_cap"]}


def _stage(run, stage, note=""):
    run.report_stage, run.report_stage_at = stage, timezone.now()
    if note:
        run.report_note = (run.report_note + "\n" + note).strip()
    run.save(update_fields=["report_stage", "report_note", "report_stage_at"])


def build(run_id):
    """Run the chain for one finished acquisition run. Safe to call again (the watchdog jobs do): a finished or
    menu-waiting run is left alone, a run whose worker was killed by a restart is resumed, and a run that another worker
    is still running is skipped (Postgres advisory lock, released automatically if that worker's connection dies)."""
    run = AcquisitionRun.objects.select_related("restaurant", "subject").get(pk=run_id)
    if run.report_stage not in ACTIVE_STAGES:
        return run
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s, %s)", [LOCK_KEY, run.pk])
        if not cursor.fetchone()[0]:
            return run
    try:
        run.refresh_from_db()
        if run.report_stage not in ACTIVE_STAGES:
            return run
        try:
            _run_steps(run)
        except Exception as exc:  # the collected report is still usable; say what stopped
            logger.exception("Report chain failed for run %s", run.pk)
            _stage(run, "done", f"Stopped early: {type(exc).__name__}. The report is shown without the later steps.")
        else:
            _stage(run, "done")
        notify_owner(run, findings_ready=bool(run.notified_at))
        return run
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)", [LOCK_KEY, run.pk])


def topup_competitors(run, competitors):
    """Same top-up for competitors with few reviews with text, at most MAX_COMPETITOR_TOPUPS paid requests per run (thinnest first)."""
    window = settings.MARKET_DATA["REVIEW_WINDOW_DAYS"]
    wanted = chain_setting("MIN_COMPETITOR_REVIEWS")
    since = timezone.now() - timedelta(days=window)
    counts = [(VenueReview.objects.filter(venue=v, published_at__gte=since).exclude(text="").count(), v) for v in competitors]
    thin = sorted(((n, v) for n, v in counts if n < wanted), key=lambda pair: pair[0])[: chain_setting("MAX_COMPETITOR_TOPUPS")]
    for _, venue in thin:
        topup_reviews(run, venue, wanted=wanted)


def topup_reviews(run, subject, wanted=None):
    """If a venue has too few reviews with text in the routine window, fetch a longer window once (one paid Outscraper request)."""
    window = settings.MARKET_DATA["REVIEW_WINDOW_DAYS"]
    wanted = wanted or chain_setting("MIN_SUBJECT_REVIEWS")
    base = VenueReview.objects.filter(venue=subject).exclude(text="")
    if base.filter(published_at__gte=timezone.now() - timedelta(days=window)).count() >= wanted:
        return
    days = chain_setting("TOPUP_DAYS")
    if base.filter(published_at__gte=timezone.now() - timedelta(days=days)).count() >= wanted:
        return  # the longer window is already stored, from an earlier top-up
    _stage(run, "topup")
    try:
        result = backfill.run_backfill(subject, days=days)
        _stage(run, "topup", f"Review top-up for {subject.name}: asked for the last {days} days; {result['received']} reviews with text received, {result['new']} new.")
    except Exception as exc:  # not fatal: the findings are built from what we already hold
        _stage(run, "topup", f"Review top-up skipped for {subject.name}: {type(exc).__name__}: {str(exc)[:160]}")


def _run_steps(run):
    restaurant, subject = run.restaurant, run.subject
    competitors = review_runner.competitors_for_restaurant(restaurant)
    venues = [subject, *competitors]
    ceiling = settings.REPORT_CHAIN["MAX_TOTAL_AI_CALLS"]
    used = 0

    topup_reviews(run, subject)
    everyone = review_runner.competitors_for_restaurant(restaurant, usable_only=False)
    topup_competitors(run, everyone)
    competitors = review_runner.competitors_for_restaurant(restaurant)  # after the top-up: drops venues with no review text at all
    venues = [subject, *competitors]
    if len(competitors) < len(everyone):
        kept = {v.pk for v in competitors}
        _stage(run, "topup", "Left out (no reviews with text): " + ", ".join(v.name for v in everyone if v.pk not in kept))

    _stage(run, "matching")
    match_menus(venues)

    _stage(run, "menu_ai")
    calls, needing = menu_ai_plan(venues)
    if calls and (calls > settings.MENU_ANALYSIS_MAX_AI_CALLS or used + calls > ceiling):
        _stage(run, "menu_ai", f"Menu AI pass skipped: {calls} calls planned, over a cap.")
    else:
        for venue in needing:
            ai_resolve.resolve_with_ai(venue)
        used += calls

    reviews_ok = False
    if competitors:
        _stage(run, "reviews")
        planned = review_plan(subject, competitors)
        if planned["planned_ai_calls"] > planned["call_cap"] or used + planned["planned_ai_calls"] > ceiling:
            _stage(run, "reviews", f"Review analysis skipped: {planned['planned_ai_calls']} calls planned, over a cap.")
        else:
            analysis = review_runner.create_run(subject, competitors, organization=restaurant.organization, user=run.initiated_by)
            review_dispatch.execute(analysis.pk)
            analysis.refresh_from_db()
            used += planned["planned_ai_calls"]
            reviews_ok = analysis.status in (analysis.Status.COMPLETE, analysis.Status.PARTIAL)
            if not reviews_ok:
                _stage(run, "reviews", "Review analysis did not finish; the standout cards use the raw data only.")
    else:
        _stage(run, "reviews", "Review analysis skipped: no competitors.")

    _stage(run, "synthesis")
    info = synthesis_runner.plan(subject, competitors, open_prompt=True, organization=run.organization)
    if not info["within_cap"] or used + info["planned_ai_calls"] > ceiling:
        _stage(run, "synthesis", "Standout findings skipped: the data pack is over the input limit or the chain ceiling.")
    else:
        synthesis = synthesis_runner.create_run(subject, competitors, organization=restaurant.organization, user=run.initiated_by, open_prompt=True)
        synthesis_dispatch.execute(synthesis.pk)
        synthesis.refresh_from_db()
        if synthesis.status != synthesis.Status.COMPLETE:
            _stage(run, "synthesis", f"Standout findings failed ({synthesis.status}): {'; '.join(str(n) for n in synthesis.notes[-2:])[:300]}")
        else:
            kept, dropped = len(synthesis.findings), len(synthesis.dropped)
            _stage(run, "synthesis", f"Standout findings: {kept} kept, {dropped} dropped." + (" None survived the checks, so no cards." if not kept else ""))
