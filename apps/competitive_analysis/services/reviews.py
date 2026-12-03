from datetime import date, timedelta

from django.db.models import Q
from django.utils import timezone

from apps.restaurants.models import Review
from apps.competitive_analysis.models import ReviewAcquisition
from apps.integrations.models import ProviderDataPolicy


ALLOWED_PERIODS = {30, 90, 180, 365}


def normalize_reviews(restaurant, records, *, start_date, end_date):
    """Idempotently import already-authorized review records, without reviewer identity."""
    saved = 0
    for record in records:
        published = record.get("published_at")
        if published and timezone.is_aware(published):
            published = published.date()
        if published and not (start_date <= published <= end_date):
            continue
        external_id = str(record.get("external_id") or record.get("review_id") or "").strip()
        if not external_id:
            continue
        _, created = Review.objects.update_or_create(
            restaurant=restaurant,
            provider=record.get("provider", "outscraper"),
            external_id=external_id,
            defaults={
                "rating": record.get("rating"),
                "text": record.get("text", ""),
                "published_at": record.get("published_at"),
                "source_url": record.get("source_url", ""),
                "owner_response": record.get("owner_response", ""),
                "raw_data": {},
            },
        )
        saved += int(created)
    return saved


def record_review_coverage(restaurant, *, period_days=90, limit=100, job=None, error=""):
    if period_days not in ALLOWED_PERIODS:
        raise ValueError("Review period must be 30, 90, 180, or 365 days.")
    end_date = date.today()
    start_date = end_date - timedelta(days=period_days)
    reviews = Review.objects.filter(restaurant=restaurant, provider="outscraper").filter(
        Q(published_at__date__gte=start_date, published_at__date__lte=end_date)
    )
    dates = list(reviews.exclude(published_at=None).values_list("published_at", flat=True))
    policy = ProviderDataPolicy.objects.filter(provider="outscraper").first()
    expires_at = timezone.now() + timedelta(days=policy.retention_days) if policy and policy.retention_days else None
    return ReviewAcquisition.objects.create(
        restaurant=restaurant,
        job=job,
        requested_start=start_date,
        requested_end=end_date,
        actual_earliest=min((value.date() for value in dates), default=None),
        actual_latest=max((value.date() for value in dates), default=None),
        reviews_retrieved=reviews.count(),
        unique_reviews=reviews.values("external_id").distinct().count(),
        text_reviews=reviews.exclude(text="").count(),
        collection_limit=limit,
        pagination_status="unknown",
        appears_complete=False,
        status="failed" if error else "partial",
        error_message=error[:2000],
        expires_at=expires_at,
    )
