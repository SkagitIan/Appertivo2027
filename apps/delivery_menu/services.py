from decimal import Decimal, InvalidOperation

from .models import ItemRecommendation, MenuAnalysis


DEFAULTS = {"commission_percent": "25", "food_cost_percent": "32", "packaging_per_item": "1.50"}
LIMITS = {"commission_percent": (0, 60), "food_cost_percent": (5, 80), "packaging_per_item": (0, 10)}
BUNDLE_CATEGORIES = {"sides", "drinks", "desserts", "beverages", "add-ons"}


def clean_assumptions(raw):
    """Owner-entered assumptions: numbers within sane limits, falling back to the defaults for blanks or junk."""
    cleaned = {}
    for key, default in DEFAULTS.items():
        try:
            value = Decimal(str((raw or {}).get(key, "")).strip().lstrip("$").rstrip("%"))
        except (InvalidOperation, ValueError):
            value = Decimal(default)
        low, high = LIMITS[key]
        cleaned[key] = format(min(max(value, Decimal(low)), Decimal(high)).normalize(), "f")
    if Decimal(cleaned["commission_percent"]) + Decimal(cleaned["food_cost_percent"]) >= 100:
        return dict(DEFAULTS)
    return cleaned


def latest_assumptions(restaurant):
    last = restaurant.delivery_menu_analyses.first()
    return clean_assumptions(last.assumptions if last else {})


def contribution(price, assumptions):
    """What one sale leaves after the platform's cut, food cost and packaging."""
    keep = Decimal("1") - Decimal(assumptions["commission_percent"]) / 100 - Decimal(assumptions["food_cost_percent"]) / 100
    return (price * keep - Decimal(assumptions["packaging_per_item"])).quantize(Decimal(".01"))


def analyze_menu(restaurant, menu, assumptions=None):
    assumptions = clean_assumptions(assumptions or DEFAULTS)
    items = list(menu.items.all())
    analysis = MenuAnalysis.objects.create(restaurant=restaurant, menu=menu, assumptions={**assumptions, "version": 2})
    for index, item in enumerate(items):
        price = item.base_price
        value = None
        score = 30
        if price is not None:
            value = contribution(price, assumptions)
            score = max(0, min(100, int(value * 8)))
        name = item.original_name or "Unnamed item"
        description = item.description or ""
        category = item.normalized_category or item.section or "Uncategorized"
        if value is None:
            decision, reason = ItemRecommendation.Decision.FIX, "Add a price so we can estimate what this item contributes."
        elif value < 0:
            decision, reason = ItemRecommendation.Decision.REMOVE, "With your commission, food cost and packaging numbers this item loses money on delivery."
        elif value < 4:
            decision, reason = ItemRecommendation.Decision.FIX, "The item contributes little after estimated delivery costs; review its price or packaging."
        elif category.lower() in BUNDLE_CATEGORIES:
            decision, reason = ItemRecommendation.Decision.BUNDLE, "This item can raise the order value when paired with a main item."
        else:
            decision, reason = ItemRecommendation.Decision.KEEP, "Positive estimated contribution and a straightforward delivery role."
        ItemRecommendation.objects.create(analysis=analysis, menu_item=item, item_index=index, name=name, category=category, description=description, price=price, decision=decision, score=score, estimated_contribution=value, reason=reason, included=decision != ItemRecommendation.Decision.REMOVE)
    return analysis


def summarize(analysis):
    """Counts and totals for the header of the results."""
    recs = list(analysis.recommendations.all())
    counts = {d: sum(1 for r in recs if r.decision == d) for d in ItemRecommendation.Decision.values}
    known = [r.estimated_contribution for r in recs if r.estimated_contribution is not None]
    return {"total": len(recs), "counts": counts, "unpriced": sum(1 for r in recs if r.price is None),
            "median": sorted(known)[len(known) // 2] if known else None}


def website_menu_for_import(restaurant):
    """The website-read menu items that could be turned into the owner's delivery menu (None when there isn't one)."""
    from apps.workspace.menu_source import restaurant_menu

    menu = restaurant_menu(restaurant)
    return menu if menu["source"] == "website" and menu["items"] else None


def import_website_menu(restaurant):
    """Save the menu we read from the restaurant's own site as a canonical menu. No AI call (already extracted)."""
    from apps.menu_acquisition.services import save_normalized_menu

    source = website_menu_for_import(restaurant)
    if source is None:
        raise ValueError("We haven't read a menu from your website.")
    normalized = [{"name": i["name"][:300], "category": (i["category"] or "Uncategorized")[:120], "description": i["description"] or "",
                   "price": float(i["price"]) if i["price"] else None, "price_text": "", "ingredients": [], "modifiers": []} for i in source["items"]]
    raw = "\n".join(f"{i['name']} {i['price'] or ''}" for i in normalized)
    return save_normalized_menu(restaurant, normalized, raw, source_name="Menu from your website", source_url=restaurant.venue.website if restaurant.venue_id else "",
                                origin="website", sales_channel="website_imported")


def _decimal(value):
    try:
        return Decimal(str(value)).quantize(Decimal(".01")) if value not in (None, "") else None
    except (InvalidOperation, TypeError, ValueError):
        return None
