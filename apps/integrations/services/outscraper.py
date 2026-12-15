import hashlib
import json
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
        from apps.integrations.services.policies import require_provider_permission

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


def _review_groups(payload):
    groups = payload if isinstance(payload, list) else payload.get("data", payload.get("results", []))
    if isinstance(groups, dict):
        groups = [groups]
    flattened = []
    for group in groups or []:
        if isinstance(group, list):
            flattened.extend(item for item in group if isinstance(item, dict))
        elif isinstance(group, dict):
            flattened.append(group)
    return flattened


def submit_venue_reviews(place_id, *, limit, start_date, api_key=None, timeout=None, ignore_empty=True):
    """Queue a Google Maps reviews request (newest first, since start_date). Returns (request ID, IntegrationRequest).

    ignore_empty asks Outscraper (ignoreEmpty) to return only reviews that have text.
    """
    from datetime import datetime, time as dt_time, timezone as dt_timezone
    from apps.integrations.services.policies import require_provider_permission

    require_provider_permission("outscraper", "allow_store_content")
    cutoff = int(datetime.combine(start_date, dt_time.min, tzinfo=dt_timezone.utc).timestamp())
    params = {"query": place_id, "reviewsLimit": int(limit), "sort": "newest", "cutoff": cutoff}
    if ignore_empty:
        params["ignoreEmpty"] = "true"
    return submit_request("/google-maps-reviews", params, "reviews", api_key=api_key, timeout=timeout)


def parse_venue_reviews(payload, *, start_date, end_date, ignore_empty=True):
    """Review records from a finished Google Maps reviews request, limited to start_date..end_date.

    Each record is a plain dict with review_id, rating, text, published_at (aware datetime or None), source_url and
    owner_response.
    """
    from datetime import datetime, timezone as dt_timezone

    records = []
    for group in _review_groups(payload):
        reviews = group.get("reviews_data")
        if reviews is None:
            reviews = group.get("reviews")
        if reviews is None and "review_text" in group:
            reviews = [group]
        for item in reviews if isinstance(reviews, list) else []:
            if not isinstance(item, dict):
                continue
            published_at = None
            try:
                if item.get("review_timestamp"):
                    published_at = datetime.fromtimestamp(int(item["review_timestamp"]), tz=dt_timezone.utc)
            except (TypeError, ValueError, OSError):
                published_at = None
            if published_at and not (start_date <= published_at.date() <= end_date):
                continue
            if ignore_empty and not str(item.get("review_text") or "").strip():
                continue  # star-only review: nothing to analyze (also filtered by Outscraper's ignoreEmpty)
            review_id = str(item.get("review_id") or item.get("reviews_id") or item.get("review_link") or "")
            if not review_id:
                review_id = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()
            records.append({
                "review_id": review_id[:255], "rating": item.get("review_rating"), "text": item.get("review_text") or "",
                "published_at": published_at, "source_url": (item.get("review_link") or "")[:1000],
                "owner_response": item.get("owner_answer") or "",
            })
    return records


# ----- Async requests -----
# Outscraper recommends async=true: submit, then read /requests/{id} after the expected run time (usually 1-3 minutes).
# Holding the connection open with async=false times out under load. Results stay available 4 hours after completion.

RETRY_LATER_PHRASES = ("too many requests", "try again later")


def _payload_error(payload, label, status):
    from apps.integrations.services.provider_errors import ProviderError

    message = str(payload.get("errorMessage") or payload.get("error"))[:500]
    retryable = any(phrase in message.lower() for phrase in RETRY_LATER_PHRASES)
    return ProviderError(f"{label} failed ({status}): {message}", provider="outscraper", status_code=status, retryable=retryable)


def _api_key(api_key):
    key = api_key or settings.OUTSCRAPER_API_KEY
    if not key:
        raise IntegrationNotConfigured("Set OUTSCRAPER_API_KEY to retrieve Outscraper data.")
    return key


def submit_request(path, params, operation, *, api_key=None, timeout=None):
    """Queue an Outscraper request. Returns (request ID, IntegrationRequest). The log carries the estimated cost."""
    from apps.integrations.services.policies import require_provider_permission
    from apps.integrations.services.provider_errors import ProviderError, configured_cost, error_from_exception, error_from_response, finish_log, start_log

    require_provider_permission("outscraper", "allow_query")
    key = _api_key(api_key)
    log = start_log("outscraper", operation, dict(params), estimated_cost=configured_cost(settings.OUTSCRAPER_ESTIMATED_COST_USD))
    try:
        response = requests.get(f"{settings.OUTSCRAPER_BASE_URL}{path}", headers={"X-API-KEY": key}, params={**params, "async": "true"},
                                timeout=timeout or settings.OUTSCRAPER_SUBMIT_TIMEOUT)
        if response.status_code >= 400:
            raise error_from_response("outscraper", response, operation)
        payload = response.json()
        if isinstance(payload, dict) and payload.get("error"):
            raise _payload_error(payload, f"outscraper {operation}", response.status_code)
        request_id = str(payload.get("id") or "") if isinstance(payload, dict) else ""
        if not request_id:
            raise ProviderError(f"outscraper {operation} returned no request ID.", provider="outscraper", retryable=True)
    except Exception as exc:
        error = error_from_exception("outscraper", exc, operation)
        finish_log(log, "failed", error=error)
        raise error from exc
    finish_log(log, "started", response_metadata={"http_status": response.status_code, "outscraper_request_id": request_id})
    return request_id, log


def get_request_result(request_id, *, api_key=None, timeout=None):
    """Return the finished payload, or None while Outscraper is still working. A failed request raises (retryable)."""
    from apps.integrations.services.provider_errors import ProviderError, error_from_exception, error_from_response

    try:
        response = requests.get(f"{settings.OUTSCRAPER_BASE_URL}/requests/{request_id}", headers={"X-API-KEY": _api_key(api_key)},
                                timeout=timeout or settings.OUTSCRAPER_SUBMIT_TIMEOUT)
        if response.status_code == 204:
            raise ProviderError("outscraper request finished with failure and no results.", provider="outscraper", status_code=204, retryable=True)
        if response.status_code >= 400:
            raise error_from_response("outscraper", response, "request_result")
        payload = response.json()
    except ProviderError:
        raise
    except Exception as exc:
        raise error_from_exception("outscraper", exc, "request_result") from exc
    if isinstance(payload, dict) and payload.get("error"):
        raise _payload_error(payload, "outscraper request_result", response.status_code)
    status = str(payload.get("status", "")).lower() if isinstance(payload, dict) else "success"
    if status == "pending":
        return None
    if status == "failure":
        from apps.integrations.services.provider_errors import update_log

        update_log("outscraper", "reviews", "outscraper_request_id", str(request_id), "failed", error="Outscraper finished the request with failure.")
        raise ProviderError("outscraper request finished with failure.", provider="outscraper", retryable=True)
    _record_result(request_id, payload)
    return payload


def slim_reviews_payload(payload):
    """What we keep of a finished reviews response: place facts and each review's text, rating, date and owner reply. No author names, links or photos."""
    data = payload.get("data") if isinstance(payload, dict) else payload
    groups = []
    for group in (data if isinstance(data, list) else [data]):
        if isinstance(group, list):
            group = {"reviews_data": group}
        if not isinstance(group, dict):
            continue
        reviews = group.get("reviews_data") or []
        groups.append({
            "place": {k: group.get(k) for k in ("name", "google_id", "rating", "reviews", "business_status", "type") if k in group},
            "reviews": [{k: r.get(k) for k in ("review_id", "review_datetime_utc", "review_rating", "review_text", "review_likes", "owner_answer", "owner_answer_timestamp_datetime_utc") if k in r}
                        for r in reviews[:500] if isinstance(r, dict)],
        })
    return {"groups": groups}


def _record_result(request_id, payload):
    from apps.integrations.services.provider_errors import update_log

    try:
        slim = slim_reviews_payload(payload)
        reviews = [r for g in slim["groups"] for r in g["reviews"]]
        dates = sorted(str(r.get("review_datetime_utc") or "") for r in reviews)
        summary = {"returned": len(reviews), "with_text": sum(1 for r in reviews if str(r.get("review_text") or "").strip()),
                   "first_date": dates[0] if dates else None, "last_date": dates[-1] if dates else None,
                   "place_reported_total": next((g["place"].get("reviews") for g in slim["groups"] if g["place"].get("reviews") is not None), None)}
        update_log("outscraper", "reviews", "outscraper_request_id", str(request_id), "succeeded", response_metadata=summary, raw=slim)
    except Exception as error:  # keeping the raw copy is best effort, but a failure here should be seen
        from apps.activity.errors import report_error

        report_error(error, "outscraper.keep_raw_reviews", request_id=request_id)
