import uuid
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import requests
from django.conf import settings
from django.utils import timezone
from apps.integrations.models import EnrichmentRule, IntegrationRequest
from apps.restaurants.models import ExternalBusinessIdentity, PlaceSnapshot
from apps.activity.models import ActivityEvent

class IntegrationNotConfigured(RuntimeError):
    pass


def _field_list(value, *, prefix=None):
    if isinstance(value, str):
        fields = [item.strip() for item in value.split(",") if item.strip()]
    else:
        fields = [str(item).strip() for item in (value or []) if str(item).strip()]
    if not fields or any("*" in field for field in fields):
        raise ValueError("Google Places field masks must be explicit and cannot use '*'.")
    if prefix and any((not field.startswith(prefix)) for field in fields):
        raise ValueError(f"Google Places field mask must use the '{prefix}' prefix.")
    if prefix is None and any(field.startswith("places.") for field in fields):
        raise ValueError("Place Details field masks must not use the 'places.' prefix.")
    return fields


def _retention_expiry(policy, observed_at):
    if policy.allow_indefinite_retention:
        return None
    if not policy.retention_days:
        return observed_at
    return observed_at + timedelta(days=policy.retention_days)


def _response_payload(response):
    try:
        return response.json()
    except ValueError:
        return {"error_text": response.text[:2000]}


def _response_error(response):
    payload = _response_payload(response)
    return json.dumps(payload, ensure_ascii=False)[:2000]


def _address_component(components, component_type, *, short=False):
    for component in components or []:
        if component_type in component.get("types", []):
            return component.get("shortText" if short else "longText", "")
    return ""


def _normalized_place(raw, place_id):
    location = raw.get("location") or {}
    display_name = raw.get("displayName") or {}
    address_components = raw.get("addressComponents", [])
    return {
        "place_id": place_id,
        "resource_name": raw.get("name", ""),
        "display_name": display_name.get("text", "") if isinstance(display_name, dict) else str(display_name),
        "display_name_language_code": display_name.get("languageCode", "") if isinstance(display_name, dict) else "",
        "formatted_address": raw.get("formattedAddress", ""),
        "short_formatted_address": raw.get("shortFormattedAddress", ""),
        "address_components": address_components,
        "city": _address_component(address_components, "locality") or _address_component(address_components, "postal_town"),
        "region": _address_component(address_components, "administrative_area_level_1", short=True),
        "postal_address": raw.get("postalAddress", {}),
        "location": location,
        "latitude": location.get("latitude"),
        "longitude": location.get("longitude"),
        "viewport": raw.get("viewport", {}),
        "plus_code": raw.get("plusCode", {}),
        "types": raw.get("types", []),
        "primary_type": raw.get("primaryType", ""),
        "primary_type_display_name": raw.get("primaryTypeDisplayName", {}),
        "business_status": raw.get("businessStatus", ""),
        "google_maps_uri": raw.get("googleMapsUri", ""),
        "google_maps_links": raw.get("googleMapsLinks", {}),
        "website_uri": raw.get("websiteUri", ""),
        "national_phone_number": raw.get("nationalPhoneNumber", ""),
        "international_phone_number": raw.get("internationalPhoneNumber", ""),
        "opening_date": raw.get("openingDate", {}),
        "time_zone": raw.get("timeZone", {}),
        "utc_offset_minutes": raw.get("utcOffsetMinutes"),
        "regular_opening_hours": raw.get("regularOpeningHours", {}),
        "regular_secondary_opening_hours": raw.get("regularSecondaryOpeningHours", []),
        "current_opening_hours": raw.get("currentOpeningHours", {}),
        "current_secondary_opening_hours": raw.get("currentSecondaryOpeningHours", []),
        "price_level": raw.get("priceLevel", ""),
        "price_range": raw.get("priceRange", {}),
        "rating": raw.get("rating"),
        "user_rating_count": raw.get("userRatingCount"),
        "service_attributes": {
            key: raw.get(key) for key in (
                "dineIn", "takeout", "delivery", "reservable", "outdoorSeating", "servesBeer",
                "servesWine", "servesCocktails", "servesCoffee", "servesBreakfast", "servesBrunch",
                "servesLunch", "servesDinner", "servesDessert", "servesVegetarianFood", "goodForChildren",
                "goodForGroups", "goodForWatchingSports", "liveMusic", "allowsDogs", "menuForChildren",
                "pureServiceAreaBusiness",
            ) if key in raw
        },
        "parking_options": raw.get("parkingOptions", {}),
        "payment_options": raw.get("paymentOptions", {}),
        "accessibility_options": raw.get("accessibilityOptions", {}),
        "editorial_summary": raw.get("editorialSummary", {}),
    }

class GooglePlacesService:
    def __init__(self, api_key=None, timeout=15):
        self.api_key = api_key or settings.PLACES_API_KEY
        self.timeout = timeout
        self.base_url = settings.PLACES_API_BASE_URL.rstrip("/")

    def _headers(self, field_mask=None):
        if not self.api_key:
            raise IntegrationNotConfigured("Set GOOGLE_PLACES_API_KEY to use Google Places.")
        headers = {"X-Goog-Api-Key": self.api_key, "Content-Type": "application/json"}
        if field_mask:
            headers["X-Goog-FieldMask"] = field_mask
        return headers

    def autocomplete(self, query, session_token=None, region_codes=None):
        from apps.integrations.services.policies import require_provider_permission

        require_provider_permission("google_places", "allow_query")
        require_provider_permission("google_places", "allow_customer_display")
        query = query.strip()
        if len(query) < 3:
            return []
        request_id = str(uuid.uuid4())
        rule = EnrichmentRule.objects.filter(provider="google_places", operation="autocomplete").first()
        if rule and not rule.enabled:
            raise IntegrationNotConfigured("Google Places autocomplete is disabled by its enrichment rule.")
        fields = ",".join(_field_list(rule.fields_requested)) if rule and rule.fields_requested else ",".join(_field_list(settings.PLACES_AUTOCOMPLETE_FIELDS))
        try:
            cost = rule.estimated_cost_usd if rule else (Decimal(settings.PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD) if settings.PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD else None)
        except InvalidOperation:
            cost = None
        log = IntegrationRequest.objects.create(provider="google_places", operation="autocomplete", request_id=request_id, fields_requested=fields.split(","), request_metadata={"query_length": len(query)}, estimated_cost_usd=cost)
        # Keep the first-pass selector request identical to Google's minimal
        # working request. Candidate filtering happens after selection.
        body = {"input": query}
        if session_token:
            body["sessionToken"] = session_token
        if region_codes:
            body["includedRegionCodes"] = region_codes
        response = None
        try:
            response = requests.post(f"{self.base_url}/places:autocomplete", headers=self._headers(fields), json=body, timeout=self.timeout)
            if response.status_code >= 400:
                raise IntegrationNotConfigured(f"Google Places Autocomplete failed ({response.status_code}): {_response_error(response)}")
            response.raise_for_status()
            data = response.json()
            log.raw_response = data if settings.PLACES_STORE_RAW_RESPONSES else {}
            log.response_metadata = {"http_status": response.status_code}
            log.retention_expires_at = _retention_expiry(require_provider_permission("google_places", "allow_store_content"), timezone.now())
            log.status = "succeeded"
            return data.get("suggestions", [])
        except (IntegrationNotConfigured, requests.RequestException, ValueError) as exc:
            log.status = "failed"
            log.error_message = str(exc)[:2000]
            if response is not None:
                log.response_metadata = {"http_status": response.status_code}
                log.raw_response = _response_payload(response) if settings.PLACES_STORE_RAW_RESPONSES else {}
            raise
        finally:
            log.completed_at = timezone.now()
            log.save()

    def search_text(self, query, *, max_results=10):
        """Search Places API (New) with an explicit, bounded response field mask."""
        from apps.integrations.services.policies import require_provider_permission

        policy = require_provider_permission("google_places", "allow_query")
        require_provider_permission("google_places", "allow_store_content")
        if not self.api_key:
            raise IntegrationNotConfigured("Set GOOGLE_PLACES_API_KEY to search Google Places.")
        query = query.strip()
        if not query:
            return []
        if not 1 <= max_results <= 20:
            raise ValueError("max_results must be between 1 and 20.")
        fields = _field_list(settings.PLACES_TEXT_SEARCH_FIELDS, prefix="places.")
        request_id = str(uuid.uuid4())
        log = IntegrationRequest.objects.create(
            provider="google_places", operation="text_search", request_id=request_id,
            fields_requested=fields, request_metadata={"query_length": len(query), "max_results": max_results},
        )
        response = None
        try:
            response = requests.post(
                f"{self.base_url}/places:searchText",
                headers=self._headers(",".join(fields)),
                json={"textQuery": query, "pageSize": max_results},
                timeout=self.timeout,
            )
            if response.status_code >= 400:
                raise IntegrationNotConfigured(f"Google Places Text Search failed ({response.status_code}): {_response_error(response)}")
            response.raise_for_status()
            data = response.json()
            places = data.get("places", [])[:max_results]
            log.status = "succeeded"
            log.raw_response = data if settings.PLACES_STORE_RAW_RESPONSES else {}
            log.response_metadata = {"http_status": response.status_code, "result_count": len(places)}
            log.retention_expires_at = _retention_expiry(policy, timezone.now())
            return places
        except (IntegrationNotConfigured, requests.RequestException, ValueError) as exc:
            log.status = "failed"
            log.error_message = str(exc)[:2000]
            if response is not None:
                log.response_metadata = {"http_status": response.status_code}
                log.raw_response = _response_payload(response) if settings.PLACES_STORE_RAW_RESPONSES else {}
            raise
        finally:
            log.completed_at = timezone.now()
            log.save()

    def select_place(self, restaurant, place_id):
        identity, _ = ExternalBusinessIdentity.objects.update_or_create(
            restaurant=restaurant, provider="google_places", external_id=place_id,
            defaults={"selected_at": timezone.now()},
        )
        ActivityEvent.objects.create(event_type="place_selected", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, object_type="ExternalBusinessIdentity", object_id=str(identity.pk), metadata={"provider": "google_places"})
        return identity

    def get_details(self, restaurant, place_id, fields=None, force_refresh=False, session_token=None):
        from apps.integrations.services.policies import require_provider_permission

        require_provider_permission("google_places", "allow_query")
        policy = require_provider_permission("google_places", "allow_store_content")
        rule = EnrichmentRule.objects.filter(provider="google_places", operation="place_details").first()
        if rule and not rule.enabled:
            raise IntegrationNotConfigured("Google Places details are disabled by their enrichment rule.")
        configured_fields = rule.fields_requested if rule and rule.fields_requested else settings.PLACES_DETAILS_FIELDS
        fields = _field_list(fields or configured_fields)
        cache_seconds = rule.cache_seconds if rule else settings.PLACES_CACHE_SECONDS
        identity, _ = ExternalBusinessIdentity.objects.get_or_create(restaurant=restaurant, provider="google_places", external_id=place_id)
        latest = restaurant.place_snapshots.filter(place_id=place_id, expires_at__gt=timezone.now()).first()
        requested_fields = set(fields)
        if latest and requested_fields.issubset(set(latest.fields_requested)) and not force_refresh:
            IntegrationRequest.objects.create(provider="google_places", operation="place_details", request_id=str(uuid.uuid4()), cache_key=f"place:{place_id}", status="cached", fields_requested=fields, request_metadata={"place_id": place_id}, response_metadata={"cached_snapshot_id": latest.pk}, raw_response=latest.raw_response if settings.PLACES_STORE_RAW_RESPONSES else {}, estimated_cost_usd=Decimal("0"), completed_at=timezone.now(), retention_expires_at=latest.retention_expires_at)
            return latest
        request_id = str(uuid.uuid4())
        try:
            cost = rule.estimated_cost_usd if rule else (Decimal(settings.PLACES_DETAILS_ESTIMATED_COST_USD) if settings.PLACES_DETAILS_ESTIMATED_COST_USD else None)
        except InvalidOperation:
            cost = None
        log = IntegrationRequest.objects.create(provider="google_places", operation="place_details", request_id=request_id, fields_requested=fields, request_metadata={"place_id": place_id}, estimated_cost_usd=cost)
        ActivityEvent.objects.create(event_type="api_enrichment_started", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, request_id=request_id, metadata={"provider": "google_places", "operation": "place_details"})
        response = None
        try:
            # Passing the Autocomplete session token ends the session, so Google bills the session
            # instead of every keystroke request. See docs/API_INTEGRATIONS.md.
            params = {"sessionToken": session_token} if session_token else None
            response = requests.get(f"{self.base_url}/places/{place_id}", headers=self._headers(",".join(fields)), params=params, timeout=self.timeout)
            if response.status_code >= 400:
                raise IntegrationNotConfigured(f"Google Places Details failed ({response.status_code}): {_response_error(response)}")
            response.raise_for_status()
            raw = response.json()
            normalized = _normalized_place(raw, place_id)
            retrieved_at = timezone.now()
            expires_at = retrieved_at + timedelta(seconds=cache_seconds)
            retention_expires_at = _retention_expiry(policy, retrieved_at)
            if retention_expires_at and expires_at > retention_expires_at:
                expires_at = retention_expires_at  # never serve cached content past its retention limit
            stored_raw = raw if settings.PLACES_STORE_RAW_RESPONSES else {}
            snapshot = PlaceSnapshot.objects.create(restaurant=restaurant, place_id=place_id, request_id=request_id, fields_requested=fields, normalized_data=normalized, raw_response=stored_raw, estimated_cost_usd=cost, expires_at=expires_at, retention_expires_at=retention_expires_at)
            managed_fields = set(restaurant.provider_managed_fields or [])
            for field, value in {"name": normalized["display_name"], "address": normalized["formatted_address"], "phone": normalized["national_phone_number"], "website": normalized["website_uri"], "latitude": normalized["latitude"], "longitude": normalized["longitude"], "city": normalized["city"], "region": normalized["region"]}.items():
                if value not in (None, "") and (not getattr(restaurant, field) or field in managed_fields):
                    setattr(restaurant, field, value)
                    managed_fields.add(field)
            restaurant.provider_managed_fields = sorted(managed_fields)
            restaurant.provider_data_expires_at = retention_expires_at
            restaurant.save()
            identity.selected_at = identity.selected_at or retrieved_at
            identity.last_retrieved_at = retrieved_at
            identity.raw_data = {}
            identity.save()
            log.status, log.raw_response, log.response_metadata = "succeeded", stored_raw, {"snapshot_id": snapshot.pk, "http_status": response.status_code}
            log.cache_expires_at = snapshot.expires_at
            log.retention_expires_at = retention_expires_at
            ActivityEvent.objects.create(event_type="api_enrichment_completed", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, request_id=request_id, metadata={"provider": "google_places", "operation": "place_details"})
            return snapshot
        except (IntegrationNotConfigured, requests.RequestException, ValueError) as exc:
            log.status = "failed"
            log.error_message = str(exc)[:2000]
            if response is not None:
                log.response_metadata = {"http_status": response.status_code}
                log.raw_response = _response_payload(response) if settings.PLACES_STORE_RAW_RESPONSES else {}
            ActivityEvent.objects.create(event_type="error", user=restaurant.created_by, organization=restaurant.organization, restaurant=restaurant, request_id=request_id, metadata={"provider": "google_places", "message": str(exc)[:300]})
            raise
        finally:
            log.completed_at = timezone.now()
            log.save()


def _places_error(response, operation):
    from apps.integrations.services.provider_errors import error_from_response
    return error_from_response("google_places", response, operation)


def search_text_page(query, *, latitude=None, longitude=None, radius_meters=30000, rectangle=None, page_token=None, max_results=20, field_mask=None, api_key=None, timeout=15):
    """One page of Text Search. Returns (places, next_page_token or "", IntegrationRequest).

    `rectangle` = (south, west, north, east) is a hard boundary (locationRestriction); otherwise a latitude/longitude gives a soft
    bias circle (radius capped at 50 km by Google). To read the next page send the same query and area with `page_token`.
    """
    from apps.integrations.services.policies import require_provider_permission
    from apps.integrations.services.provider_errors import configured_cost, error_from_exception, finish_log, start_log

    require_provider_permission("google_places", "allow_query")
    key = api_key or settings.PLACES_API_KEY
    if not key:
        raise IntegrationNotConfigured("Set GOOGLE_PLACES_API_KEY to search Google Places.")
    fields = _field_list(field_mask or settings.PLACES_TEXT_SEARCH_FIELDS, prefix="places.")
    body = {"textQuery": query.strip(), "pageSize": max(1, min(20, max_results)), "languageCode": "en"}
    if rectangle is not None:
        south, west, north, east = rectangle
        body["locationRestriction"] = {"rectangle": {"low": {"latitude": south, "longitude": west}, "high": {"latitude": north, "longitude": east}}}
    elif latitude is not None and longitude is not None:
        body["locationBias"] = {"circle": {"center": {"latitude": float(latitude), "longitude": float(longitude)}, "radius": float(min(radius_meters, 50000))}}
    if page_token:
        body["pageToken"] = page_token
    cost = configured_cost(settings.PLACES_TEXT_SEARCH_ESTIMATED_COST_USD)
    log = start_log("google_places", "text_search", {"query_length": len(query), "biased": "locationBias" in body, "restricted": "locationRestriction" in body, "page": bool(page_token)}, estimated_cost=cost, fields=fields)
    try:
        response = requests.post(
            f"{settings.PLACES_API_BASE_URL.rstrip('/')}/places:searchText",
            headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": ",".join(["nextPageToken", *fields]), "Content-Type": "application/json"},
            json=body, timeout=timeout,
        )
        if response.status_code >= 400:
            raise _places_error(response, "text search")
        data = response.json()
        places, next_token = data.get("places", []), data.get("nextPageToken") or ""
        from apps.integrations.services.provider_errors import bounded_raw, keep_until

        finish_log(log, "succeeded", response_metadata={"http_status": response.status_code, "result_count": len(places), "has_next_page": bool(next_token)}, raw=bounded_raw({"places": places}))
        log.retention_expires_at = keep_until()
        log.save(update_fields=["retention_expires_at"])
        return places, next_token, log
    except Exception as exc:
        error = error_from_exception("google_places", exc, "text search")
        finish_log(log, "failed", error=error)
        raise error from exc


def search_text_near(query, *, latitude=None, longitude=None, radius_meters=30000, max_results=5, field_mask=None, api_key=None, timeout=15):
    """Text Search with an optional location bias. Returns (places, IntegrationRequest).

    Used to match an AI-named competitor ("name, address") to a real Google place. The field mask
    (PLACES_TEXT_SEARCH_FIELDS) already includes status, website and location, so no Details call is
    needed to decide whether a candidate is usable.
    """
    places, _, log = search_text_page(query, latitude=latitude, longitude=longitude, radius_meters=radius_meters, max_results=max_results, field_mask=field_mask, api_key=api_key, timeout=timeout)
    return places, log


def fetch_place_details(place_id, *, fields=None, api_key=None, timeout=15):
    """Place Details for a shared venue (no organization). Returns (normalized, raw, fields, IntegrationRequest)."""
    from apps.integrations.services.policies import require_provider_permission
    from apps.integrations.services.provider_errors import configured_cost, error_from_exception, finish_log, start_log

    require_provider_permission("google_places", "allow_query")
    require_provider_permission("google_places", "allow_store_content")
    key = api_key or settings.PLACES_API_KEY
    if not key:
        raise IntegrationNotConfigured("Set GOOGLE_PLACES_API_KEY to retrieve Place Details.")
    fields = _field_list(fields or settings.PLACES_DETAILS_FIELDS)
    cost = configured_cost(settings.PLACES_DETAILS_ESTIMATED_COST_USD)
    log = start_log("google_places", "place_details", {"place_id": place_id}, estimated_cost=cost, fields=fields)
    try:
        response = requests.get(
            f"{settings.PLACES_API_BASE_URL.rstrip('/')}/places/{place_id}",
            headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": ",".join(fields)}, timeout=timeout,
        )
        if response.status_code >= 400:
            raise _places_error(response, "place details")
        raw = response.json()
        finish_log(log, "succeeded", response_metadata={"http_status": response.status_code})
        return _normalized_place(raw, place_id), raw, fields, log
    except Exception as exc:
        error = error_from_exception("google_places", exc, "place details")
        finish_log(log, "failed", error=error)
        raise error from exc
