"""Link existing onboarded restaurants to a shared Venue using their stored Place Details (no API calls)."""
from decimal import Decimal, InvalidOperation

from django.db import migrations


def _decimal(value):
    try:
        return Decimal(str(value)).quantize(Decimal("0.000001")) if value not in (None, "") else None
    except (InvalidOperation, TypeError):
        return None


def backfill(apps, schema_editor):
    Restaurant = apps.get_model("restaurants", "Restaurant")
    Identity = apps.get_model("restaurants", "ExternalBusinessIdentity")
    Snapshot = apps.get_model("restaurants", "PlaceSnapshot")
    Venue = apps.get_model("market_data", "Venue")
    for restaurant in Restaurant.objects.filter(venue__isnull=True):
        identity = Identity.objects.filter(restaurant=restaurant, provider="google_places").order_by("-selected_at", "-pk").first()
        if not identity:
            continue
        snapshot = Snapshot.objects.filter(restaurant=restaurant, place_id=identity.external_id).order_by("-retrieved_at").first()
        data = snapshot.normalized_data if snapshot else {}
        venue, created = Venue.objects.get_or_create(google_place_id=identity.external_id, defaults={"name": data.get("display_name") or restaurant.name})
        if created:
            venue.address = data.get("formatted_address") or restaurant.address
            venue.city = data.get("city") or restaurant.city
            venue.region = data.get("region") or restaurant.region
            venue.latitude = _decimal(data.get("latitude")) or restaurant.latitude
            venue.longitude = _decimal(data.get("longitude")) or restaurant.longitude
            venue.website = (data.get("website_uri") or restaurant.website or "")[:500]
            venue.business_status = data.get("business_status", "")
            venue.primary_type = data.get("primary_type", "")
            if snapshot:
                venue.places_normalized = data
                venue.places_fields = snapshot.fields_requested or []
                venue.places_has_details = True
                venue.places_fetched_at = snapshot.retrieved_at
                venue.places_expires_at = snapshot.expires_at
            venue.save()
        restaurant.venue = venue
        restaurant.save(update_fields=["venue"])


class Migration(migrations.Migration):
    dependencies = [
        ("market_data", "0001_initial"),
        ("restaurants", "0005_restaurant_venue"),
    ]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
