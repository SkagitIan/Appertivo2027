"""Backfill one venue's Google reviews (with text) for a longer window than the routine lane. Paid: one Outscraper request.

Controls: the number of reviews requested is capped (MARKET_DATA_BACKFILL_MAX_REVIEWS) before the call; `plan` shows the window,
the cap and what is already stored without spending; a second request for the same venue within 15 minutes is refused.
"""
import time
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.integrations.models import IntegrationRequest
from apps.integrations.services.outscraper import get_request_result, parse_venue_reviews, submit_venue_reviews
from apps.market_data.models import VenueReview
from apps.market_data.services.reviews import store_records

RECENT_MINUTES = 15
POLL_SECONDS = 20


class BackfillRefused(RuntimeError):
    pass


def _numbers(days, limit):
    cfg = settings.MARKET_DATA
    days = int(days or cfg["BACKFILL_DAYS"])
    limit = min(int(limit or cfg["BACKFILL_MAX_REVIEWS"]), cfg["BACKFILL_MAX_REVIEWS"])
    return days, max(1, limit)


def recent_request(venue):
    since = timezone.now() - timedelta(minutes=RECENT_MINUTES)
    return IntegrationRequest.objects.filter(provider="outscraper", operation="reviews", started_at__gte=since, request_metadata__query=venue.google_place_id).first()


def plan(venue, days=None, limit=None):
    """Free preview: window, request cap, reviews with text already stored in that window, and whether a request is already in flight."""
    days, limit = _numbers(days, limit)
    today = timezone.now().date()
    start = today - timedelta(days=days)
    stored = VenueReview.objects.filter(venue=venue, published_at__date__gte=start).exclude(text="").count()
    cost = settings.OUTSCRAPER_ESTIMATED_COST_USD or None
    return {"venue": venue.name, "days": days, "start": start, "end": today, "review_cap": limit, "stored_in_window": stored,
            "only_with_text": True, "estimated_cost_usd": cost, "cost_known": bool(cost), "blocked": recent_request(venue) is not None,
            "calls": 1}


def run_backfill(venue, days=None, limit=None, *, submit=submit_venue_reviews, fetch=get_request_result, sleep=time.sleep):
    """Make the request, wait for it, store the reviews that have text. Returns {requested, received, new, request_id}."""
    info = plan(venue, days, limit)
    if info["blocked"]:
        raise BackfillRefused(f"A review request for {venue.name} was already sent in the last {RECENT_MINUTES} minutes; not sending another.")
    request_id, _log = submit(venue.google_place_id, limit=info["review_cap"], start_date=info["start"], ignore_empty=True)
    deadline = time.monotonic() + settings.MARKET_DATA["OUTSCRAPER_MAX_WAIT_SECONDS"]
    payload = None
    while payload is None:
        if time.monotonic() > deadline:
            raise BackfillRefused(f"Outscraper request {request_id} did not finish in time; check it later in Outscraper.")
        sleep(POLL_SECONDS)
        payload = fetch(request_id)
    records = parse_venue_reviews(payload, start_date=info["start"], end_date=info["end"], ignore_empty=True)
    new = store_records(venue, records)
    return {"requested": info["review_cap"], "received": len(records), "new": new, "request_id": request_id, "start": info["start"]}
