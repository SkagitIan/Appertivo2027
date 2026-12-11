"""Owner-started review top-up: one capped Outscraper request for more of the restaurant's own recent reviews with text.

Reached from the data check ("Get more reviews"). Nothing is fetched inside the request: it queues the existing background job
(`market_data.backfill_reviews`), which is capped (`MARKET_DATA_BACKFILL_MAX_REVIEWS` reviews, one request, refused when one
was sent in the last 15 minutes). On top of that: nothing is sent when the restaurant already has enough recent reviews, or
when reviews were requested for it in the last `COOLDOWN_DAYS`, and each owner may ask a few times a month.
"""
from datetime import timedelta

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.accounts.ratelimit import rate_limit
from apps.integrations.models import IntegrationRequest
from apps.market_data.services import backfill

from .access import owner_app
from .services import primary_restaurant

DAYS = 180  # how far back to look; the report chain tops up with the same window
COOLDOWN_DAYS = 3
ENOUGH = 30  # reviews with text in the last 90 days that make a top-up pointless


def in_progress(venue):
    """True while the background job for this venue is waiting or running."""
    return ProcrastinateJob.objects.filter(task_name="market_data.backfill_reviews", status__in=["todo", "doing"], args__venue_id=venue.pk).exists()


def refusal(venue):
    """A readable reason a top-up should not start now, or ''."""
    from .data_check import REVIEW_WINDOW_DAYS, recent_review_count

    if in_progress(venue):
        return "We're already fetching more reviews for you."
    if recent_review_count(venue) >= ENOUGH:
        return "You already have plenty of recent reviews."
    since = timezone.now() - timedelta(days=COOLDOWN_DAYS)
    if IntegrationRequest.objects.filter(provider="outscraper", operation="reviews", started_at__gte=since, request_metadata__query=venue.google_place_id).exists():
        return f"We fetched reviews for you in the last {COOLDOWN_DAYS} days, so there's nothing new to get yet. Try again later."
    return ""


def queue(venue):
    def defer():
        from apps.market_data.tasks import backfill_reviews

        backfill_reviews.defer(venue_id=venue.pk, days=DAYS)

    transaction.on_commit(defer)


@owner_app
@require_POST
@rate_limit("review_topup", 3, 30 * 24 * 3600)
def more(request):
    restaurant = primary_restaurant(request.user)
    target = request.POST.get("next") or ""
    back = target if target.startswith("/app/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}) else "app-overview"
    if restaurant is None or not restaurant.venue_id:
        messages.error(request, "Finish setting up your restaurant first so we know which reviews to fetch.")
        return redirect(back)
    reason = refusal(restaurant.venue)
    if reason:
        messages.info(request, reason)
        return redirect(back)
    queue(restaurant.venue)
    messages.success(request, f"Fetching up to {backfill._numbers(DAYS, None)[1]} more of your recent reviews. This takes a few minutes; the page updates itself.")
    return redirect(back)
