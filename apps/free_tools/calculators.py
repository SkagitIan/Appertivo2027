"""Pure arithmetic for the free calculators. Money is Decimal; nothing here touches the network or database."""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def parse_decimal(raw, minimum=Decimal("0"), maximum=Decimal("100000")):
    """Parse user text such as "$1,250.50" into a Decimal within bounds, or raise ValueError."""
    text = (raw or "").strip().replace("$", "").replace(",", "").replace("%", "")
    if text == "":
        raise ValueError("required")
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise ValueError("not a number") from error
    if not value.is_finite() or value < minimum or value > maximum:
        raise ValueError("out of range")
    return value


def delivery_breakdown(subtotal, commission_pct, other_fee_pct, food_cost_pct, packaging, promo_cost):
    """What the restaurant keeps from one delivery order, and the delivery price that matches dine-in dollars.

    Percentages are 0-100. Dine-in comparison: same subtotal, same food cost, no commission, fees, or packaging.
    """
    commission = money(subtotal * commission_pct / 100)
    other_fees = money(subtotal * other_fee_pct / 100)
    food_cost = money(subtotal * food_cost_pct / 100)
    keep = money(subtotal - commission - other_fees - food_cost - packaging - promo_cost)
    dine_in_keep = money(subtotal - food_cost)
    result = {
        "commission": commission, "other_fees": other_fees, "food_cost": food_cost, "packaging": money(packaging),
        "promo_cost": money(promo_cost), "keep": keep, "dine_in_keep": dine_in_keep,
        "difference": money(dine_in_keep - keep),
        "keep_pct": money(keep / subtotal * 100) if subtotal else None,
    }
    take_rate = (commission_pct + other_fee_pct) / 100
    if take_rate < 1:
        # Food cost stays the same dollars. Solve D*(1-take) - food_cost - packaging - promo = subtotal - food_cost.
        result["breakeven_price"] = money((dine_in_keep + food_cost + packaging + promo_cost) / (1 - take_rate))
        result["breakeven_markup_pct"] = money((result["breakeven_price"] / subtotal - 1) * 100)
    else:
        result["breakeven_price"] = None
        result["breakeven_markup_pct"] = None
    return result


def plate_cost(ingredients):
    """ingredients: list of (name, cost) Decimals. Returns total."""
    return money(sum((cost for _name, cost in ingredients), Decimal("0")))


def menu_pricing(plate, menu_price, target_food_cost_pct):
    """Food cost %, contribution margin, and the price implied by a target food cost %."""
    out = {"plate_cost": money(plate)}
    if menu_price:
        out["food_cost_pct"] = money(plate / menu_price * 100)
        out["margin"] = money(menu_price - plate)
    else:
        out["food_cost_pct"] = None
        out["margin"] = None
    if target_food_cost_pct:
        out["target_price"] = money(plate / (target_food_cost_pct / 100))
    else:
        out["target_price"] = None
    return out
