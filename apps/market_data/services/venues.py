"""Create and update shared Venue records."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone

from apps.market_data.models import Region, Venue
from apps.restaurants.models import ExternalBusinessIdentity


def _decimal(value):
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.000001"))
    except (InvalidOperation, TypeError):
        return None


def _display_name(place):
    name = place.get("displayName") or {}
    return name.get("text", "") if isinstance(name, dict) else str(name or "")


def subject_place_id(restaurant):
    identity = ExternalBusinessIdentity.objects.filter(restaurant=restaurant, provider="google_places").order_by("-selected_at", "-pk").first()
    return identity.external_id if identity else ""


def ensure_subject_venue(restaurant):
    """Link the owner's restaurant to its shared Venue, using the onboarding Place Details (no API call)."""
    place_id = subject_place_id(restaurant)
    # Older/orphaned customer records can retain the canonical Venue link while
    # losing the ExternalBusinessIdentity row. Restore that identity from the
    # already-linked Google Place ID instead of making the owner onboard again.
    if not place_id and restaurant.venue_id:
        place_id = restaurant.venue.google_place_id
        ExternalBusinessIdentity.objects.get_or_create(
            restaurant=restaurant, provider="google_places", external_id=place_id,
            defaults={"selected_at": timezone.now()},
        )
    if not place_id:
        raise ValueError("This restaurant has no Google place yet. Finish onboarding first.")
    venue, _ = Venue.objects.get_or_create(google_place_id=place_id, defaults={"name": restaurant.name})
    snapshot = restaurant.place_snapshots.filter(place_id=place_id).order_by("-retrieved_at").first()
    if snapshot and (not venue.places_has_details or (venue.places_fetched_at and snapshot.retrieved_at > venue.places_fetched_at)):
        apply_details(venue, snapshot.normalized_data, snapshot.raw_response, snapshot.fields_requested, fetched_at=snapshot.retrieved_at, expires_at=snapshot.expires_at)
    elif not venue.places_has_details:
        # No stored details: fall back to the owner's restaurant fields; a DETAILS task will fill the rest.
        venue.name = restaurant.name or venue.name
        venue.address, venue.city, venue.region = restaurant.address, restaurant.city, restaurant.region
        venue.country_code = restaurant.country_code
        venue.latitude, venue.longitude, venue.website = restaurant.latitude, restaurant.longitude, restaurant.website
        venue.save()
    if restaurant.venue_id != venue.pk:
        restaurant.venue = venue
        restaurant.save(update_fields=["venue", "updated_at"])
    return venue


def apply_details(venue, normalized, raw, fields, *, fetched_at=None, expires_at=None):
    fetched_at = fetched_at or timezone.now()
    venue.name = normalized.get("display_name") or venue.name
    venue.address = normalized.get("formatted_address") or venue.address
    venue.city = normalized.get("city") or venue.city
    venue.region = normalized.get("region") or venue.region
    for component in normalized.get("address_components") or []:
        if "country" in component.get("types", []):
            venue.country_code = (component.get("shortText") or "")[:2]
    venue.latitude = _decimal(normalized.get("latitude")) or venue.latitude
    venue.longitude = _decimal(normalized.get("longitude")) or venue.longitude
    venue.website = (normalized.get("website_uri") or venue.website or "")[:500]
    venue.business_status = normalized.get("business_status") or venue.business_status
    venue.primary_type = normalized.get("primary_type") or venue.primary_type
    venue.places_normalized = normalized
    venue.places_raw = raw if settings.PLACES_STORE_RAW_RESPONSES else {}
    venue.places_fields = list(fields or [])
    venue.places_has_details = True
    venue.places_fetched_at = fetched_at
    venue.places_expires_at = expires_at or fetched_at + timedelta(seconds=settings.PLACES_CACHE_SECONDS)
    venue.save()
    return venue


def upsert_from_search(place):
    """Create or refresh a Venue from a Text Search result. Never discards fuller Place Details."""
    place_id = place.get("id")
    venue, created = Venue.objects.get_or_create(
        google_place_id=place_id,
        defaults={
            "name": _display_name(place)[:200] or place_id,
            "pricegap_site_failures": 0,
            "pricegap_site_blocked": False,
            "pricegap_site_block_reason": "",
        },
    )
    location = place.get("location") or {}
    if not venue.places_has_details or created:
        venue.name = _display_name(place)[:200] or venue.name
        venue.address = (place.get("formattedAddress") or venue.address)[:300]
        venue.latitude = _decimal(location.get("latitude")) or venue.latitude
        venue.longitude = _decimal(location.get("longitude")) or venue.longitude
        venue.primary_type = place.get("primaryType") or venue.primary_type
    venue.website = (place.get("websiteUri") or venue.website or "")[:500]
    venue.business_status = place.get("businessStatus") or venue.business_status
    venue.save()
    return venue


def needs_details(venue, *, force=False):
    if force or not venue.places_has_details:
        return True
    return bool(venue.places_expires_at and venue.places_expires_at <= timezone.now())


def region_for(venue):
    if not venue.city:
        return None
    region, _ = Region.objects.get_or_create(city=venue.city, region=venue.region or "", country_code=venue.country_code or "")
    return region
