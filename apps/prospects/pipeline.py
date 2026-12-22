"""The high-level, stored-data-only interface used by the Appertivo prospects skill."""
from django.conf import settings

from apps.market_data.models import Venue, WebsiteEmail

from . import build, sweep
from .models import Prospect
from .scoring import score_venue


def _threshold(name, default):
    return int(settings.PROSPECTS.get(name, default))


def ranked_candidates(*, city="", query="", limit=10):
    venues = sweep.connection_candidates()
    if city:
        venues = [venue for venue in venues if city.casefold() in (venue.city or "").casefold()]
    if query:
        needle = query.casefold()
        venues = [venue for venue in venues if needle in f"{venue.name} {venue.city} {venue.address}".casefold()]
    ranked = []
    for venue in venues:
        evaluation = score_venue(venue)
        ranked.append((venue, evaluation))
    ranked.sort(key=lambda row: (row[1]["fit_score"] >= _threshold("MIN_FIT_SCORE", 60), row[1]["fit_score"], row[1]["quality_score"], row[0].pk), reverse=True)
    return ranked[: max(1, int(limit))]


def _email_rows(venue):
    return [
        {
            "address": row.address,
            "source_url": row.source_url,
            "source_kind": row.source_kind,
            "usable": row.usable,
            "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        }
        for row in WebsiteEmail.objects.filter(venue=venue).order_by("-usable", "address", "source_url")
    ]


def serialize_candidate(venue, evaluation):
    return {
        "venue_id": venue.pk,
        "name": venue.name,
        "address": venue.address,
        "city": venue.city,
        "website": venue.website,
        "quality_score": evaluation["quality_score"],
        "fit_score": evaluation["fit_score"],
        "assessment": evaluation["assessment"],
        "quality": evaluation["quality"],
        "fit": evaluation["fit"],
        "menu_change": evaluation["menu_change"],
        "emails": _email_rows(venue),
    }


def serialize_prospect(prospect):
    evaluation = prospect.score_breakdown or score_venue(prospect.venue)
    send_blocker = ""
    try:
        from .send import problem

        send_blocker = problem(prospect)
    except Exception:
        send_blocker = "Could not check send configuration."
    return {
        "id": prospect.pk,
        "status": prospect.status,
        "venue": serialize_candidate(prospect.venue, evaluation),
        "email": prospect.email,
        "email_source": prospect.email_source,
        "all_referenced_emails": _email_rows(prospect.venue),
        "prospect_page_url": build.public_url(prospect),
        "email_hook": prospect.hook,
        "subject": prospect.subject,
        "body": prospect.body,
        "draft_ready": bool(prospect.email and prospect.subject and prospect.body),
        "sendable_now": not bool(send_blocker),
        "send_blocker": send_blocker,
        "quality_score": prospect.quality_score,
        "fit_score": prospect.fit_score,
    }


def run(*, venue_id=None, city="", query="", limit=10, min_fit_score=None, min_quality_score=None, force=False):
    """Find one qualifying candidate, run the existing comparison build, and return a handoff."""
    if venue_id is not None:
        venue = Venue.objects.filter(pk=venue_id).first()
        if venue is None:
            return {"status": "not_found", "message": f"No venue with id {venue_id}."}
        if not build.eligible(venue):
            return {"status": "ineligible", "message": "The venue is closed, a customer restaurant, missing a website, or missing a usable stored menu."}
        evaluation = score_venue(venue)
        ranked = [(venue, evaluation)]
    else:
        ranked = ranked_candidates(city=city, query=query, limit=limit)
    minimum_fit = _threshold("MIN_FIT_SCORE", 60) if min_fit_score is None else int(min_fit_score)
    minimum_quality = _threshold("MIN_QUALITY_SCORE", 60) if min_quality_score is None else int(min_quality_score)
    chosen = next(((venue, evaluation) for venue, evaluation in ranked if evaluation["fit_score"] >= minimum_fit and evaluation["quality_score"] >= minimum_quality), None)
    if chosen is None:
        return {
            "status": "no_good_candidate",
            "criteria": {"minimum_fit_score": minimum_fit, "minimum_quality_score": minimum_quality},
            "candidates": [serialize_candidate(venue, evaluation) for venue, evaluation in ranked],
        }
    venue, evaluation = chosen
    prospect = build.build(venue, force=force)
    if prospect is None:
        return {"status": "pipeline_blocked", "candidate": serialize_candidate(venue, evaluation), "message": "The venue has no usable stored menu."}
    # Build stores the same evaluation, but refresh it after the build so newly
    # indexed website emails are reflected in the returned scores.
    evaluation = score_venue(venue)
    prospect.quality_score = evaluation["quality_score"]
    prospect.fit_score = evaluation["fit_score"]
    prospect.score_breakdown = evaluation
    prospect.save(update_fields=["quality_score", "fit_score", "score_breakdown", "updated_at"])
    return {
        "status": "ready" if prospect.status == Prospect.Status.DRAFT else "no_hook",
        "criteria": {"minimum_fit_score": minimum_fit, "minimum_quality_score": minimum_quality},
        "prospect": serialize_prospect(prospect),
    }
