import hashlib
import json
import re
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


def fetch_venue_reviews(place_id, *, limit, start_date, end_date, api_key=None, timeout=None):
    """Fetch reviews newest-first between start_date and end_date for a shared venue.

    Returns (records, IntegrationRequest). Each record is a plain dict with review_id, rating, text,
    published_at (aware datetime or None), source_url and owner_response. Raw payloads are not kept
    unless OUTSCRAPER_STORE_RAW_RESPONSES is on.
    """
    from datetime import datetime, time as dt_time, timezone as dt_timezone
    from apps.competitive_analysis.services.policies import require_provider_permission
    from apps.integrations.services.provider_errors import configured_cost, error_from_exception, error_from_response, finish_log, start_log

    require_provider_permission("outscraper", "allow_query")
    require_provider_permission("outscraper", "allow_store_content")
    key = api_key or settings.OUTSCRAPER_API_KEY
    if not key:
        raise IntegrationNotConfigured("Set OUTSCRAPER_API_KEY to retrieve review data.")
    cutoff = int(datetime.combine(start_date, dt_time.min, tzinfo=dt_timezone.utc).timestamp())
    params = {"query": place_id, "reviewsLimit": int(limit), "sort": "newest", "cutoff": cutoff, "async": "false"}
    cost = configured_cost(settings.OUTSCRAPER_ESTIMATED_COST_USD)
    log = start_log("outscraper", "reviews", {"place_id": place_id, "limit": limit, "cutoff": cutoff}, estimated_cost=cost)
    try:
        response = requests.get(f"{settings.OUTSCRAPER_BASE_URL}/google-maps-reviews", headers={"X-API-KEY": key}, params=params, timeout=timeout or settings.OUTSCRAPER_TIMEOUT)
        if response.status_code >= 400:
            raise error_from_response("outscraper", response, "reviews")
        payload = response.json()
    except Exception as exc:
        error = error_from_exception("outscraper", exc, "reviews")
        finish_log(log, "failed", error=error)
        raise error from exc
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
            review_id = str(item.get("review_id") or item.get("reviews_id") or item.get("review_link") or "")
            if not review_id:
                review_id = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()
            records.append({
                "review_id": review_id[:255], "rating": item.get("review_rating"), "text": item.get("review_text") or "",
                "published_at": published_at, "source_url": (item.get("review_link") or "")[:1000],
                "owner_response": item.get("owner_answer") or "",
            })
    finish_log(log, "succeeded", response_metadata={"http_status": response.status_code, "review_count": len(records)},
               raw=payload if settings.OUTSCRAPER_STORE_RAW_RESPONSES else None)
    return records, log


# ----- Yelp and Tripadvisor (Outscraper) -----
# Paths and parameters follow Outscraper's Python SDK (outscraper/client.py): GET /yelp-search, GET /yelp/reviews and
# GET /tripadvisor-reviews, each with `query` and `limit`. Outscraper's API reference could not be reached while this was
# written, so response field names are read defensively from several likely keys and the business-level fields are kept
# raw on the listing until a live run confirms them. There is no Tripadvisor search endpoint.

BUSINESS_KEYS = {
    "name": ("name", "title", "biz_name", "business_name"),
    "url": ("url", "biz_url", "business_url", "link", "query"),
    "rating": ("rating", "stars", "business_rating", "reviews_rating", "rating_value", "average_rating"),
    "review_count": ("reviews", "reviews_count", "review_count", "total_reviews", "num_reviews", "reviews_total"),
    "ranking": ("ranking", "ranking_string", "rank", "ranking_text", "popularity"),
    "address": ("address", "full_address", "location", "address_string"),
}
REVIEW_KEYS = {
    "id": ("review_id", "id", "reviewId", "review_link", "url"),
    "rating": ("review_rating", "rating", "stars", "review_stars"),
    "text": ("review_text", "text", "comment", "review", "content", "description"),
    "date": ("review_datetime_utc", "review_date", "date", "published_at", "published_date", "time", "review_timestamp", "created"),
    "owner_response": ("owner_answer", "owner_response", "owner_replies", "business_response", "response", "reply", "management_response"),
    "url": ("review_link", "review_url", "url"),
}
REVIEW_LIST_KEYS = ("reviews_data", "reviews", "reviews_list")
PERSONAL_KEY_PARTS = ("author", "user", "reviewer", "profile", "avatar", "photo", "name", "location", "friends", "elite")


def _first(item, keys):
    for key in keys:
        value = item.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def _number(value):
    if isinstance(value, (int, float)):
        return value
    match = re.search(r"\d[\d,]*(?:\.\d+)?", str(value or ""))
    return float(match.group().replace(",", "")) if match else None


def _parse_date(value):
    from datetime import datetime, timezone as dt_timezone
    from django.utils.dateparse import parse_date, parse_datetime

    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or str(value).isdigit():
        try:
            number = int(value)
            return datetime.fromtimestamp(number / 1000 if number > 10**11 else number, tz=dt_timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    text = str(value).strip()
    parsed = parse_datetime(text.replace(" ", "T", 1) if re.match(r"\d{4}-\d\d-\d\d \d", text) else text)
    if parsed is None:
        day = parse_date(text[:10])
        if day is None:
            for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y"):
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
        else:
            parsed = datetime(day.year, day.month, day.day)
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_timezone.utc)


def _text(value):
    if isinstance(value, list):  # Yelp's owner_replies is a list
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = _first(value, ("text", "body", "comment", "response"))
    return str(value or "")


def _without_personal(item):
    return {key: value for key, value in item.items() if not any(part in key.lower() for part in PERSONAL_KEY_PARTS)}


def normalize_business(item):
    rating, count = _number(_first(item, BUSINESS_KEYS["rating"])), _number(_first(item, BUSINESS_KEYS["review_count"]))
    ranking = _first(item, BUSINESS_KEYS["ranking"])
    return {
        "name": str(_first(item, BUSINESS_KEYS["name"]) or "")[:300],
        "url": str(_first(item, BUSINESS_KEYS["url"]) or "")[:1000],
        "rating": rating if rating is not None and 0 <= rating <= 5 else None,
        "review_count": int(count) if count is not None and count >= 0 else None,
        "ranking": str(ranking or "")[:300] if not isinstance(ranking, (dict, list)) else "",
        "address": _text(_first(item, BUSINESS_KEYS["address"]))[:300],
        "raw": {key: value for key, value in item.items() if key not in REVIEW_LIST_KEYS},
    }


def normalize_review(item):
    review_id = str(_first(item, REVIEW_KEYS["id"]) or "")
    if not review_id:
        review_id = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()
    rating = _number(_first(item, REVIEW_KEYS["rating"]))
    return {
        "review_id": review_id[:255], "rating": rating if rating is not None and 0 <= rating <= 5 else None,
        "text": _text(_first(item, REVIEW_KEYS["text"])), "published_at": _parse_date(_first(item, REVIEW_KEYS["date"])),
        "owner_response": _text(_first(item, REVIEW_KEYS["owner_response"])), "source_url": str(_first(item, REVIEW_KEYS["url"]) or "")[:1000],
        "raw": _without_personal(item),
    }


def _looks_like_review(item):
    return any(key in item for key in ("review_text", "review_rating", "review_id", "review_datetime_utc"))


def split_platform_payload(payload):
    """Return (business dicts, review dicts) from an Outscraper Yelp/Tripadvisor response, whatever its nesting."""
    businesses, reviews = [], []
    for group in _review_groups(payload):
        nested = next((group[key] for key in REVIEW_LIST_KEYS if isinstance(group.get(key), list)), None)
        if nested is not None:
            businesses.append(group)
            reviews.extend(item for item in nested if isinstance(item, dict))
        elif _looks_like_review(group):
            reviews.append(group)
        else:
            businesses.append(group)
    return businesses, reviews


def _platform_get(path, params, operation, *, api_key=None, timeout=None):
    from apps.competitive_analysis.services.policies import require_provider_permission
    from apps.integrations.services.provider_errors import configured_cost, error_from_exception, error_from_response, finish_log, start_log

    require_provider_permission("outscraper", "allow_query")
    key = api_key or settings.OUTSCRAPER_API_KEY
    if not key:
        raise IntegrationNotConfigured("Set OUTSCRAPER_API_KEY to retrieve Yelp and Tripadvisor data.")
    log = start_log("outscraper", operation, {key_: value for key_, value in params.items() if key_ != "async"}, estimated_cost=configured_cost(settings.OUTSCRAPER_ESTIMATED_COST_USD))
    try:
        response = requests.get(f"{settings.OUTSCRAPER_BASE_URL}{path}", headers={"X-API-KEY": key}, params=params, timeout=timeout or settings.OUTSCRAPER_TIMEOUT)
        if response.status_code >= 400:
            raise error_from_response("outscraper", response, operation)
        payload = response.json()
        if isinstance(payload, dict) and payload.get("error"):
            raise ValueError(str(payload.get("errorMessage") or payload.get("error"))[:500])
    except Exception as exc:
        error = error_from_exception("outscraper", exc, operation)
        finish_log(log, "failed", error=error)
        raise error from exc
    return payload, log, response.status_code


def search_yelp(query, *, limit, api_key=None, timeout=None):
    """Search Yelp through Outscraper. Returns (normalized businesses, IntegrationRequest)."""
    from apps.integrations.services.provider_errors import finish_log

    payload, log, status = _platform_get("/yelp-search", {"query": query, "limit": int(limit), "async": "false"}, "yelp_search", api_key=api_key, timeout=timeout)
    businesses, _ = split_platform_payload(payload)
    results = [normalize_business(item) for item in businesses]
    finish_log(log, "succeeded", response_metadata={"http_status": status, "result_count": len(results)})
    return results, log


def _links_in(item):
    for value in item.values():
        if isinstance(value, str) and value.startswith("http"):
            yield value


def search_tripadvisor(query, *, limit, api_key=None, timeout=None):
    """Search Tripadvisor restaurants (SearchType=e) through Outscraper. Returns (results, IntegrationRequest).

    The documented response example is empty, so each result keeps every http link it carries and the caller picks the
    Restaurant_Review page.
    """
    from apps.integrations.services.provider_errors import finish_log

    params = {"query": query, "SearchType": "e", "limit": int(limit), "async": "false"}
    payload, log, status = _platform_get("/tripadvisor-search", params, "tripadvisor_search", api_key=api_key, timeout=timeout)
    items, _ = split_platform_payload(payload)
    results = [{**normalize_business(item), "links": list(_links_in(item))} for item in items]
    finish_log(log, "succeeded", response_metadata={"http_status": status, "result_count": len(results)})
    return results, log


def fetch_platform_reviews(platform, url, *, limit, sort=None, api_key=None, timeout=None):
    """Fetch a Yelp or Tripadvisor listing's newest reviews. Returns (business or None, review records, IntegrationRequest)."""
    from apps.integrations.services.provider_errors import finish_log

    path = {"yelp": "/yelp-reviews", "tripadvisor": "/tripadvisor-reviews"}[platform]
    params = {"query": url, "limit": int(limit), "async": "false"}
    if sort:
        params["sort"] = sort
    payload, log, status = _platform_get(path, params, f"{platform}_reviews", api_key=api_key, timeout=timeout)
    businesses, reviews = split_platform_payload(payload)
    business = normalize_business(businesses[0]) if businesses else None
    records = [normalize_review(item) for item in reviews][: int(limit)]
    finish_log(log, "succeeded", response_metadata={"http_status": status, "review_count": len(records), "business_found": business is not None})
    return business, records, log
