"""Where the free tools read a restaurant's menu and local context. Reads stored data only; never calls a provider."""
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.market_data.models import ExtractedMenu, RegionalFinding, RegionalProfile


def restaurant_menu(restaurant):
    """The menu to work from: the newest thing the owner gave us (pasted/uploaded), else the one read from their website.

    Returns {"source": "owner"|"website"|"", "items": [{"name", "category", "description", "price"}], "updated": datetime|None}."""
    candidates = []
    owner_menu = restaurant.intelligence_menus.filter(sales_channel="owner_submitted").first()
    if owner_menu:
        items = [{"name": i.original_name, "category": i.section or i.normalized_category, "description": i.description, "price": i.base_price}
                 for i in owner_menu.items.all()]
        if items:
            candidates.append({"source": "owner", "items": items, "updated": owner_menu.observed_at})
    if restaurant.venue_id:
        extracted = ExtractedMenu.current_for(restaurant.venue, usable_only=True)
        if extracted:
            items = [{"name": i.name, "category": i.category, "description": i.description, "price": _price(i)} for i in extracted.items.all()]
            candidates.append({"source": "owner" if extracted.origin == "owner" else "website", "items": items, "updated": extracted.extracted_at})
    if not candidates:
        return {"source": "", "items": [], "updated": None}
    return max(candidates, key=lambda c: c["updated"] or timezone.now() - timedelta(days=36500))


def _price(item):
    value = item.price_min
    return value if isinstance(value, Decimal) else None


def local_context(restaurant, limit=12):
    """Seasonal and local-ingredient findings for the restaurant's town, if the regional profile has been built."""
    from apps.market_data.services.venues import region_for

    if not restaurant.venue_id:
        return []
    region = region_for(restaurant.venue)
    if region is None:
        return []
    profile = RegionalProfile.objects.filter(region=region).first()
    if profile is None:
        return []
    wanted = [RegionalFinding.Section.LOCAL_INGREDIENT, RegionalFinding.Section.SEASONAL, RegionalFinding.Section.LOCAL_FAVORITE]
    return [f.title for f in profile.findings.filter(section__in=wanted)[:limit]]
