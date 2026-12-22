"""Find restaurants we know that are still prospects and draft them. Runs on a schedule (new venues and new menus show up on their own),
from the staff "Draft more" button for the backfill, and from `build_prospects`."""
from apps.market_data.models import ExtractedMenu, Venue

from . import build
from .models import Prospect


def candidates():
    """New or stale draft venues that are worth drafting, newest first.

    Approved, sent and signed-up prospects are never rewritten. Drafts and
    no-hook records are refreshed when comparison rules improve so the queue
    can pick up a safer pipeline without a manual database edit.
    """
    prospects = {p.venue_id: p for p in Prospect.objects.all()}
    return [
        venue for venue in Venue.objects.exclude(website="").order_by("-id")
        if build.eligible(venue) and (
            venue.pk not in prospects
            or (prospects[venue.pk].status in {Prospect.Status.DRAFT, Prospect.Status.NO_HOOK}
                and prospects[venue.pk].findings.get("analysis_version") != build.ANALYSIS_VERSION)
        )
    ]


def connection_candidates(*, exclude_venue_ids=None):
    """All eligible non-subscribers that can still be considered for outreach.

    A venue stays in this pool after a draft or a no-hook result. Existing
    sent, scheduled, signed-up, skipped, and do-not-contact records are not
    offered a second outreach. Customer restaurants are excluded by
    ``build.eligible``.
    """
    protected = set(
        Prospect.objects.filter(
            status__in=[
                Prospect.Status.APPROVED,
                Prospect.Status.SENT,
                Prospect.Status.SIGNED_UP,
                Prospect.Status.SKIPPED,
                Prospect.Status.DNC,
            ]
        ).values_list("venue_id", flat=True)
    )
    protected.update(exclude_venue_ids or ())
    return [
        venue
        for venue in Venue.objects.exclude(pk__in=protected).exclude(website="").order_by("-id")
        if build.eligible(venue)
    ]


def _candidate_score(venue):
    """Rank stored, complete accounts before attempting an expensive comparison."""
    menu = ExtractedMenu.current_for(venue, usable_only=True)
    nearby = len(build.nearby_venues(venue))
    return (
        nearby >= build._setting("MIN_PEERS"),
        nearby,
        bool(menu and menu.status == ExtractedMenu.Status.COMPLETE),
        bool(venue.city),
        venue.pk,
    )


def find_best(*, limit=5, exclude_venue_ids=None):
    """Build the next best connection candidates until `limit` usable drafts exist.

    This is intentionally code-only: all ranking and comparison facts come from our
    stored menus and venue records, so the button is predictable and costs nothing.
    """
    built, no_hook, attempted = 0, 0, 0
    built_ids = []
    todo = sorted(connection_candidates(exclude_venue_ids=exclude_venue_ids), key=_candidate_score, reverse=True)
    for venue in todo:
        if built >= limit:
            break
        attempted += 1
        try:
            prospect = build.build(venue)
        except Exception as error:  # one bad menu must not stop the batch
            from apps.activity.errors import report_error

            report_error(error, "prospects.find_best", venue=venue.pk)
            continue
        if prospect is None:
            continue
        if prospect.status == Prospect.Status.DRAFT:
            built += 1
            built_ids.append(prospect.pk)
        elif prospect.status == Prospect.Status.NO_HOOK:
            no_hook += 1
    return {"built": built, "built_ids": built_ids, "no_hook": no_hook, "attempted": attempted, "waiting": len(connection_candidates(exclude_venue_ids=exclude_venue_ids))}


def run(*, limit=25, dry_run=False):
    """Draft up to `limit` prospects. Returns {"waiting": n, "built": n, "no_hook": n}. Stored data only, no paid calls."""
    todo = candidates()
    out = {"waiting": len(todo), "built": 0, "no_hook": 0}
    if dry_run:
        return out
    for venue in todo[:limit]:
        try:
            prospect = build.build(venue)
        except Exception as error:  # one bad menu must not stop the rest of the batch
            from apps.activity.errors import report_error

            report_error(error, "prospects.build", venue=venue.pk)
            continue
        if prospect is None:
            continue
        out["no_hook" if prospect.status == Prospect.Status.NO_HOOK else "built"] += 1
    return out
