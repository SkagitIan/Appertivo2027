"""Outscraper review lane: a rolling window per venue, fetched incrementally."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.outscraper import fetch_venue_reviews
from apps.market_data.models import AcquisitionTask, VenueReview
from apps.market_data.services.outcomes import CostTally, Done

Status = AcquisitionTask.Status


def review_window(venue, *, force=False, today=None):
    """Return (start_date, end_date, incremental) or None when the stored reviews are fresh."""
    settings_ = settings.MARKET_DATA
    now = timezone.now()
    today = today or now.date()
    start = today - timedelta(days=settings_["REVIEW_WINDOW_DAYS"])
    fetched = venue.reviews_fetched_at
    if fetched and not force:
        if now - fetched < timedelta(days=settings_["REVIEW_REFRESH_DAYS"]):
            return None
        if fetched.date() > start:
            # Only ask for what is new since the last pull (one day of overlap for safety).
            return max(start, fetched.date() - timedelta(days=1)), today, True
    return start, today, False


def run_reviews(task):
    venue = task.venue
    window = review_window(venue)  # force_refresh re-crawls websites and re-extracts menus only; saved data here is reused while fresh
    if window is None:
        return Done(Status.CACHED, f"Reviews fetched {venue.reviews_fetched_at:%b %d}; still fresh.")
    start, end, incremental = window
    policy = require_provider_permission("outscraper", "allow_store_content")
    records, log = fetch_venue_reviews(venue.google_place_id, limit=settings.MARKET_DATA["REVIEW_LIMIT"], start_date=start, end_date=end, timeout=settings.MARKET_DATA["REVIEWS_TIMEOUT"])
    tally = CostTally()
    tally.add_log(log)
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    expires = timezone.now() + timedelta(days=policy.retention_days) if getattr(policy, "retention_days", None) else None
    created = 0
    for record in records:
        _, was_created = VenueReview.objects.update_or_create(
            venue=venue, provider="outscraper", external_id=record["review_id"],
            defaults={
                "rating": record["rating"], "text": record["text"], "published_at": record["published_at"],
                "source_url": record["source_url"], "owner_response": record["owner_response"],
                "content_expires_at": expires,
            },
        )
        created += was_created
    venue.reviews_fetched_at = timezone.now()
    venue.save(update_fields=["reviews_fetched_at", "updated_at"])
    scope = "since last pull" if incremental else f"last {settings.MARKET_DATA['REVIEW_WINDOW_DAYS']} days"
    return Done(Status.SUCCEEDED, f"{len(records)} reviews ({created} new), {scope}.")
