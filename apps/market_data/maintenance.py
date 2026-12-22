"""Housekeeping that keeps stored data inside its retention promises. Safe to run any time; deletes only what has expired."""
from datetime import timedelta

from django.utils import timezone

from apps.accounts.models import RateLimitHit
from apps.integrations.models import IntegrationRequest
from apps.market_data.models import VenueReview, SearchCell


def purge_expired(*, reviews=False, now=None):
    """Counts of what was removed. Raw provider payloads and rate-limit rows are always purged.

    Venue reviews past `content_expires_at` are only deleted with reviews=True: finished reports read them live, so
    purging them also thins old reports. That is a retention decision for the product owner, so it is opt-in."""
    now = now or timezone.now()
    counts = {
        "rate_limit_rows": RateLimitHit.objects.filter(created_at__lt=now - timedelta(days=2)).delete()[0],
        "search_cells": SearchCell.objects.filter(expires_at__lte=now).delete()[0],
        "provider_payloads": IntegrationRequest.objects.filter(retention_expires_at__lte=now).exclude(raw_response={}).update(raw_response={}),
    }
    if reviews:
        counts["reviews"] = VenueReview.objects.filter(content_expires_at__lte=now).delete()[0]
    return counts
