"""Find restaurants we know that have no prospect yet and draft them. Runs on a schedule (new venues and new menus show up on their own),
from the staff "Draft more" button for the backfill, and from `build_prospects`."""
from apps.market_data.models import Venue

from . import build
from .models import Prospect


def candidates():
    """Venues with no prospect yet that are worth drafting, newest first."""
    done = set(Prospect.objects.values_list("venue_id", flat=True))
    return [v for v in Venue.objects.exclude(pk__in=done).exclude(website="").order_by("-id") if build.eligible(v)]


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
