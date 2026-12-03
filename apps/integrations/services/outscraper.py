import hashlib
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from apps.integrations.models import IntegrationRequest
from apps.integrations.services.places import IntegrationNotConfigured
from apps.restaurants.models import Review
from apps.activity.models import ActivityEvent

class OutscraperService:
    def __init__(self, api_key=None, timeout=None):
        self.api_key = api_key or settings.OUTSCRAPER_API_KEY
        self.timeout = timeout or settings.OUTSCRAPER_TIMEOUT

    def get_reviews(self, restaurant, place_id, limit=50, sort="newest", force_refresh=False, start_date=None, end_date=None):
        from datetime import timedelta
        from apps.competitive_analysis.services.policies import require_provider_permission

        policy = require_provider_permission("outscraper", "allow_store_content")
        limit = min(max(1, int(limit)), settings.RESEARCH_MAX_REVIEWS)
        cached_reviews = Review.objects.filter(restaurant=restaurant, provider="outscraper").filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=timezone.now())).order_by("-published_at")
        if start_date:
            cached_reviews = cached_reviews.filter(published_at__date__gte=start_date)
        if end_date:
            cached_reviews = cached_reviews.filter(published_at__date__lte=end_date)
        cached_reviews = list(cached_reviews[:limit])
        if len(cached_reviews) >= limit and not force_refresh:
            IntegrationRequest.objects.create(provider="outscraper", operation="reviews", request_id=str(uuid.uuid4()), status="cached", request_metadata={"place_id": place_id, "limit": limit, "sort": sort}, response_metadata={"normalized_cache_count": len(cached_reviews)}, estimated_cost_usd=Decimal("0"), completed_at=timezone.now(), retention_expires_at=max((review.content_expires_at for review in cached_reviews if review.content_expires_at), default=None))
            return cached_reviews
        if not self.api_key:
            raise IntegrationNotConfigured("Set OUTSCRAPER_API_KEY to retrieve review data.")
        cache_material = f"{place_id}|{limit}|{sort}"
        cache_key = hashlib.sha256(cache_material.encode()).hexdigest()
        cached = IntegrationRequest.objects.filter(provider="outscraper", operation="reviews", cache_key=cache_key, status="succeeded", cache_expires_at__gt=timezone.now()).first()
        if cached and not force_refresh and cached.raw_response:
            payload = cached.raw_response
            IntegrationRequest.objects.create(provider="outscraper", operation="reviews", request_id=str(uuid.uuid4()), cache_key=cache_key, status="cached", request_metadata={"place_id": place_id, "limit": limit, "sort": sort}, response_metadata={"cached_from_request": cached.request_id}, raw_response=payload if settings.OUTSCRAPER_STORE_RAW_RESPONSES else {}, estimated_cost_usd=Decimal("0"), completed_at=timezone.now(), retention_expires_at=cached.retention_expires_at)
        else:
            request_id = str(uuid.uuid4())
            try:
                cost = Decimal(settings.OUTSCRAPER_ESTIMATED_COST_USD) if settings.OUTSCRAPER_ESTIMATED_COST_USD else None
            except InvalidOperation:
                cost = None
            log = IntegrationRequest.objects.create(provider="outscraper", operation="reviews", request_id=request_id, cache_key=cache_key, request_metadata={"place_id": place_id, "limit": limit, "sort": sort}, estimated_cost_usd=cost)
            ActivityEvent.objects.create(event_type="api_enrichment_started", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, request_id=request_id, metadata={"provider": "outscraper", "operation": "reviews"})
            try:
                response = requests.get(f"{settings.OUTSCRAPER_BASE_URL}/google-maps-reviews", headers={"X-API-KEY": self.api_key}, params={"query": place_id, "reviewsLimit": limit, "sort": sort, "async": "false"}, timeout=self.timeout)
                response.raise_for_status()
                payload = response.json()
                log.status, log.raw_response = "succeeded", payload if settings.OUTSCRAPER_STORE_RAW_RESPONSES else {}
                log.response_metadata = {"http_status": response.status_code}
                retention_seconds = policy.retention_days * 86400 if policy.retention_days else settings.OUTSCRAPER_CACHE_SECONDS
                log.cache_expires_at = timezone.now() + timedelta(seconds=min(settings.OUTSCRAPER_CACHE_SECONDS, retention_seconds))
                log.retention_expires_at = timezone.now() + timedelta(days=policy.retention_days) if policy.retention_days else None
                ActivityEvent.objects.create(event_type="api_enrichment_completed", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, request_id=request_id, metadata={"provider": "outscraper", "operation": "reviews"})
            except (requests.RequestException, ValueError) as exc:
                log.status, log.error_message = "failed", str(exc)[:2000]
                ActivityEvent.objects.create(event_type="error", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, request_id=request_id, metadata={"provider": "outscraper", "message": str(exc)[:300]})
                raise
            finally:
                log.completed_at = timezone.now()
                log.save()
        place_groups = payload if isinstance(payload, list) else payload.get("data", payload.get("results", []))
        if isinstance(place_groups, dict):
            place_groups = [place_groups]
        records = []
        for group in place_groups or []:
            reviews = group.get("reviews", []) if isinstance(group, dict) else []
            records.extend(reviews if isinstance(reviews, list) else [])
        saved = []
        for item in records:
            external_id = str(item.get("review_id") or item.get("reviews_id") or item.get("review_link") or "")
            if not external_id:
                external_id = hashlib.sha256(str(item).encode()).hexdigest()
            rating = item.get("review_rating")
            published_at = None
            timestamp = item.get("review_timestamp")
            if timestamp:
                try:
                    from datetime import datetime, timezone as dt_timezone
                    published_at = datetime.fromtimestamp(int(timestamp), tz=dt_timezone.utc)
                except (TypeError, ValueError, OSError):
                    pass
            if published_at and start_date and published_at.date() < start_date:
                continue
            if published_at and end_date and published_at.date() > end_date:
                continue
            review, _ = Review.objects.update_or_create(restaurant=restaurant, provider="outscraper", external_id=external_id, defaults={
                "author_name": "", "rating": rating,
                "text": item.get("review_text", ""), "published_at": published_at,
                "source_url": item.get("review_link", ""), "owner_response": item.get("owner_answer", "") or "", "raw_data": {},
                "content_expires_at": timezone.now() + timedelta(days=policy.retention_days) if policy.retention_days else None,
            })
            saved.append(review)
        return saved
