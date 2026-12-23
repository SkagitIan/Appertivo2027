"""Weekly / on-demand monitoring for the monthly plan.

A check = re-fetch nearby menus (free fetch; AI re-reads only pages that changed), look for new competitors (Google sweep, capped), redo the dish matching
(reused when menus are unchanged), then compare the new price list with the last one in code and email the owner what moved.
Everything paid is the same capped price run the owner already uses; this module only schedules it and reads the result.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from apps.billing import access
from apps.market_data.models import AcquisitionRun, CompetitorSet
from apps.price_check import llm_match, owner, services

from . import delta as deltas
from .models import MonitorCheck

logger = logging.getLogger(__name__)


class Refused(ValueError):
    """A reason the owner can read."""


def _s(name):
    return settings.MONITORING[name]


def on_demand_left(restaurant):
    since = timezone.now() - timedelta(days=7)
    used = MonitorCheck.objects.filter(restaurant=restaurant, kind=MonitorCheck.Kind.ON_DEMAND, started_at__gte=since).count()
    return max(0, _s("ON_DEMAND_PER_7_DAYS") - used)


def running_check(restaurant):
    return MonitorCheck.objects.filter(restaurant=restaurant, status=MonitorCheck.Status.RUNNING).first()


def last_complete(restaurant):
    return MonitorCheck.objects.filter(restaurant=restaurant, status=MonitorCheck.Status.COMPLETE).first()


def take_snapshot(restaurant):
    """The price list as stored data shows it right now (no calls)."""
    report = owner.report(restaurant)
    places = {p["venue"] for row in report["rows"] for p in row["peers"]}
    return deltas.snapshot_from_rows(report["rows"], places), report


def ensure_baseline(restaurant):
    """The starting point for the first delta: today's list, if there is one. Free."""
    if last_complete(restaurant) is not None:
        return None
    snapshot, report = take_snapshot(restaurant)
    if not snapshot["dishes"]:
        return None
    return MonitorCheck.objects.create(restaurant=restaurant, kind=MonitorCheck.Kind.BASELINE, status=MonitorCheck.Status.COMPLETE, snapshot=snapshot,
                                       finished_at=timezone.now(), note="Starting point")


def plan(restaurant):
    """What a check would do and spend at most (no calls)."""
    info = services.plan(restaurant)
    info["searches_for_new_competitors"] = bool(_s("SEARCH_NEW_COMPETITORS"))
    info["on_demand_left_this_week"] = on_demand_left(restaurant)
    return info


def start_check(restaurant, kind, user=None, *, enforce_plan=True):
    """Start a check. Refused for a restaurant without a place, while one runs, or (owner-asked) over the weekly limit."""
    if restaurant.venue is None:
        raise Refused("Finish setting up your restaurant first.")
    if enforce_plan and not access.monitoring_active(restaurant.organization):
        raise Refused("Monitoring is part of the monthly plan.")
    if running_check(restaurant) or services.runner.active_price_run(restaurant):
        raise Refused("A check is already running.")
    if kind == MonitorCheck.Kind.ON_DEMAND and not (user and user.is_staff) and on_demand_left(restaurant) <= 0:
        raise Refused("You've used this week's checks. The next one runs on Monday.")
    ensure_baseline(restaurant)
    if _s("SEARCH_NEW_COMPETITORS"):  # an expired competitor set makes this run's Google sweep look for places again
        from apps.market_data.services.competitors import ADAPTIVE_SWEEP_VERSION, SWEEP_VERSION

        CompetitorSet.objects.filter(subject=restaurant.venue, prompt_version__in=[SWEEP_VERSION, ADAPTIVE_SWEEP_VERSION], status=CompetitorSet.Status.RESOLVED, expires_at__gt=timezone.now()).update(expires_at=timezone.now())
    run = services.runner.start_price_check(restaurant, user=user, budget_usd=Decimal(str(_s("BUDGET_USD"))), recrawl=True)
    check = MonitorCheck.objects.create(restaurant=restaurant, kind=kind, started_by=user, run=run)
    queue_finish(check.pk, minutes=5)
    return check


def queue_finish(check_id, minutes):
    if settings.MARKET_DATA.get("DISPATCH") == "inline":
        return
    from .tasks import finish_check

    finish_check.configure(schedule_in={"minutes": minutes}).defer(check_id=check_id)


def finish(check_id):
    """Job body. Waits (by re-queueing itself) for the price run and the matching pass, then stores the snapshot, the delta, and emails the owner."""
    check = MonitorCheck.objects.select_related("restaurant", "run").get(pk=check_id)
    if check.status != MonitorCheck.Status.RUNNING:
        return check
    restaurant, run = check.restaurant, check.run
    waited_too_long = timezone.now() - check.started_at > timedelta(hours=_s("GIVE_UP_HOURS"))
    working = bool(run and run.status == AcquisitionRun.Status.RUNNING)
    match = restaurant.price_matches.order_by("-id").first()
    matching = bool(match and match.status in ("pending", "running"))
    if (working or matching) and not waited_too_long:
        queue_finish(check.pk, minutes=5)
        return check
    if run is not None and run.status in (AcquisitionRun.Status.BLOCKED, AcquisitionRun.Status.FAILED):
        return _fail(check, f"The price run ended as {run.status}: {run.blocked_reason[:200]}" if run.blocked_reason else f"The price run ended as {run.status}.")
    if waited_too_long:
        return _fail(check, "This took too long, so we kept your last list.")
    snapshot, _ = take_snapshot(restaurant)
    previous = last_complete(restaurant)
    check.snapshot = snapshot
    if previous is not None:
        check.delta = deltas.compare(previous.snapshot, snapshot, _s("MIN_CHANGE"))
    check.status, check.finished_at = MonitorCheck.Status.COMPLETE, timezone.now()
    check.save()
    notify(check)
    record_watched(restaurant)
    return check


def record_watched(restaurant):
    """Fresh menus are in: save the watchlist's history and send its alerts. Never fails the check."""
    from apps.price_check import watch

    try:
        watch.record(restaurant, "scan")
        watch.email_alerts(restaurant)
    except Exception as error:
        logger.error("Watchlist update failed for restaurant %s: %s: %s", restaurant.pk, type(error).__name__, str(error)[:200])


def _fail(check, note):
    check.status, check.note, check.finished_at = MonitorCheck.Status.FAILED, note[:300], timezone.now()
    check.save(update_fields=["status", "note", "finished_at"])
    return check


def recipients(restaurant):
    from apps.accounts.models import OrganizationMembership

    members = OrganizationMembership.objects.filter(organization=restaurant.organization, role__in=["owner", "admin"]).select_related("user")
    return sorted({m.user.email for m in members if m.user.email})


def notify(check):
    """Email what changed. Sent for every finished check that has a previous list to compare with, including "nothing moved". Never raises."""
    if not check.delta or check.emailed_at:
        return False
    from apps.accounts.emails import send_templated_email

    moves = check.delta["moves"]
    restaurant = check.restaurant
    subject = f"Appertivo: {len(moves)} change{'s' if len(moves) != 1 else ''} near {restaurant.name}" if moves else f"Appertivo: no price changes near {restaurant.name}"
    sent = False
    for email in recipients(restaurant):
        sent = send_templated_email(email, subject, "price_changes", {
            "restaurant_name": restaurant.name, "moves": moves[:15], "more": max(0, len(moves) - 15), "count": len(moves),
            "app_url": f"{settings.SITE_URL}/app/price-check/", "subscription_url": f"{settings.SITE_URL}/app/subscription/"}) or sent
    if sent:
        check.emailed_at = timezone.now()
        check.save(update_fields=["emailed_at"])
    return sent


def weekly():
    """Monday job: start a check for every restaurant on an active monitoring plan. Returns how many were started."""
    from apps.restaurants.models import Restaurant

    from apps.billing.models import BillingAccount

    org_ids = BillingAccount.objects.filter(monitoring_status__in=access.ACTIVE_STATUSES).values_list("organization_id", flat=True)
    started = 0
    for restaurant in Restaurant.objects.filter(organization_id__in=list(org_ids)).select_related("organization").order_by("pk")[:_s("MAX_PER_WEEKLY_RUN")]:
        try:
            start_check(restaurant, MonitorCheck.Kind.WEEKLY)
            started += 1
        except Refused as why:
            logger.info("Weekly check skipped for restaurant %s: %s", restaurant.pk, why)
        except Exception as error:  # one restaurant must not stop the rest
            logger.error("Weekly check failed to start for restaurant %s: %s: %s", restaurant.pk, type(error).__name__, str(error)[:200])
    return started
