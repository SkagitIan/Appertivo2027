"""Small session handoffs between a prospect preview and owner onboarding."""

from .events import record
from .models import Prospect


LIVE = (Prospect.Status.APPROVED, Prospect.Status.SENT, Prospect.Status.SIGNED_UP)
SESSION_KEY = "prospect_id"
CONFIRMED_SESSION_KEY = "prospect_confirmed_id"


def session_prospect(request):
    """Return the live prospect attached to this browser session, if any."""
    pk = request.session.get(SESSION_KEY)
    if not pk:
        return None
    return Prospect.objects.select_related("venue").filter(pk=pk, status__in=LIVE).first()


def remember_prospect_place(request, prospect):
    """Seed onboarding's already-seen Places results with the preview venue."""
    place_id = prospect.venue.google_place_id
    if not place_id:
        return
    remembered = request.session.setdefault("places_suggestions", {})
    remembered[place_id] = {
        "name": prospect.venue.name[:200],
        "address": prospect.venue.address[:300],
    }
    request.session.modified = True


def confirm_session_prospect(request, place_id):
    """Attribute a confirmed Google place to the preview, then retain one report handoff."""
    prospect = session_prospect(request)
    if prospect is None:
        return None
    if prospect.venue.google_place_id != place_id:
        # The owner chose a different place after using "Search again".
        request.session.pop(SESSION_KEY, None)
        request.session.modified = True
        return None
    request.session[CONFIRMED_SESSION_KEY] = prospect.pk
    request.session.pop(SESSION_KEY, None)
    request.session.modified = True
    record(prospect, "restaurant_confirmed", source="onboarding")
    return prospect


def forget_session_prospect(request):
    request.session.pop(SESSION_KEY, None)
    request.session.pop(CONFIRMED_SESSION_KEY, None)
    request.session.modified = True


def record_first_report(request):
    """Record the first Appertivo page opened after a prospect is confirmed."""
    pk = request.session.pop(CONFIRMED_SESSION_KEY, None)
    if not pk:
        return None
    request.session.modified = True
    prospect = Prospect.objects.filter(pk=pk).first()
    if prospect is not None:
        record(prospect, "first_report_opened", source="app")
    return prospect
