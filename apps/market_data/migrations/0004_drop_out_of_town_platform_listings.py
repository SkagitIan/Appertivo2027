"""Remove Yelp/Tripadvisor listings matched to a same-named place in another town, and the reviews saved from them.

Run 4 matched Cask & Cleaver Steakhouse (Mount Vernon, WA) to Cask & Cleaver Brewing (100 Mile House, BC). The lane
now requires the venue's city in the listing URL or address; this applies the same rule to rows already saved.
"""
import re

from django.db import migrations


def _letters(value):
    return re.sub(r"[^a-z]", "", (value or "").lower())


def drop_out_of_town(apps, schema_editor):
    PlatformListing = apps.get_model("market_data", "PlatformListing")
    VenueReview = apps.get_model("market_data", "VenueReview")
    for listing in PlatformListing.objects.select_related("venue").exclude(url=""):
        town = _letters(listing.venue.city)
        address = (listing.raw or {}).get("address", "") if isinstance(listing.raw, dict) else ""
        if not town or town in _letters(listing.url) or town in _letters(str(address)):
            continue
        VenueReview.objects.filter(venue_id=listing.venue_id, provider=listing.platform).delete()
        listing.delete()


class Migration(migrations.Migration):
    dependencies = [("market_data", "0003_platforms_social_regional_profile")]
    operations = [migrations.RunPython(drop_out_of_town, migrations.RunPython.noop)]
