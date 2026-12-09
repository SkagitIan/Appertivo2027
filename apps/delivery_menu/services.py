from decimal import Decimal, InvalidOperation

from .models import ItemRecommendation, MenuAnalysis


ASSUMPTIONS = {"commission_percent": 25, "packaging_per_item": "1.50", "food_cost_percent": 32, "version": 1}


def analyze_menu(restaurant, menu_file):
    items = (menu_file.normalized_menu or {}).get("items", [])
    analysis = MenuAnalysis.objects.create(restaurant=restaurant, menu_file=menu_file, assumptions=ASSUMPTIONS)
    for index, item in enumerate(items):
        price = _decimal(item.get("price"))
        contribution = None
        score = 30
        if price is not None:
            contribution = (price * (Decimal("1") - Decimal(".25") - Decimal(".32")) - Decimal("1.50")).quantize(Decimal(".01"))
            score = max(0, min(100, int(contribution * 8)))
        name = item.get("name", "Unnamed item")
        description = item.get("description", "")
        category = item.get("category", "Uncategorized")
        if contribution is None:
            decision, reason = ItemRecommendation.Decision.FIX, "Add a price so we can estimate what this item contributes."
        elif contribution < 0:
            decision, reason = ItemRecommendation.Decision.REMOVE, "The default commission, food cost, and packaging assumptions make this item negative."
        elif contribution < 4:
            decision, reason = ItemRecommendation.Decision.FIX, "The item contributes little after estimated delivery costs; review its price or packaging."
        elif category.lower() in {"sides", "drinks", "desserts", "beverages", "add-ons"}:
            decision, reason = ItemRecommendation.Decision.BUNDLE, "This item can raise the order value when paired with a main item."
        else:
            decision, reason = ItemRecommendation.Decision.KEEP, "Positive estimated contribution and a straightforward delivery role."
        ItemRecommendation.objects.create(analysis=analysis, item_index=index, name=name, category=category, description=description, price=price, decision=decision, score=score, estimated_contribution=contribution, reason=reason, included=decision != ItemRecommendation.Decision.REMOVE)
    return analysis


def _decimal(value):
    try:
        return Decimal(str(value)).quantize(Decimal(".01")) if value not in (None, "") else None
    except (InvalidOperation, TypeError, ValueError):
        return None

