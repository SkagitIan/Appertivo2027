"""Find restaurants we know that have no prospect yet and draft them. Runs on a schedule (new venues and new menus show up on their own),
from the staff "Draft more" button for the backfill, and from `build_prospects`."""
from apps.market_data.models import ExtractedMenu, Venue

from . import build
from .models import Prospect


def candidates():
    """Venues with no prospect yet that are worth drafting, newest first."""
    done = set(Prospect.objects.values_list("venue_id", flat=True))
    return [v for v in Venue.objects.exclude(pk__in=done).exclude(website="").order_by("-id") if build.eligible(v)]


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


def find_best(*, limit=5):
    """Build the next best connection candidates until `limit` usable drafts exist.

    This is intentionally code-only: all ranking and comparison facts come from our
    stored menus and venue records, so the button is predictable and costs nothing.
    """
    built, no_hook, attempted = 0, 0, 0
    built_ids = []
    todo = sorted(candidates(), key=_candidate_score, reverse=True)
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
    return {"built": built, "built_ids": built_ids, "no_hook": no_hook, "attempted": attempted, "waiting": len(candidates())}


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
