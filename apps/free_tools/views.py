"""Public calculators. GET-driven so results are shareable links; nothing is stored."""
from decimal import Decimal

from django.shortcuts import render

from . import calculators as calc
from .catalog import FREE_TOOLS

HUNDRED = Decimal("100")


def index(request):
    from django.urls import reverse

    from apps.workspace.tool_catalog import TOOLS

    account_tools = [{**t, "url": reverse(t["url_name"])} for t in TOOLS if t["free"] and t["available"]]
    return render(request, "free_tools/index.html", {"tools": FREE_TOOLS, "account_tools": account_tools})


def _read(request, name, errors, default=None, minimum=Decimal("0"), maximum=Decimal("100000")):
    raw = request.GET.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return calc.parse_decimal(raw, minimum, maximum)
    except ValueError:
        errors[name] = "Enter a valid number."
        return default


def delivery_calculator(request):
    errors = {}
    values = {name: request.GET.get(name, "") for name in ("subtotal", "commission", "other_fees", "food_cost", "packaging", "promo")}
    result = None
    if "subtotal" in request.GET:
        subtotal = _read(request, "subtotal", errors, minimum=Decimal("0.01"))
        if subtotal is None and "subtotal" not in errors:
            errors["subtotal"] = "Enter the order subtotal."
        commission = _read(request, "commission", errors, Decimal("0"), maximum=HUNDRED)
        other = _read(request, "other_fees", errors, Decimal("0"), maximum=HUNDRED)
        food = _read(request, "food_cost", errors, Decimal("0"), maximum=HUNDRED)
        packaging = _read(request, "packaging", errors, Decimal("0"))
        promo = _read(request, "promo", errors, Decimal("0"))
        if not errors:
            result = calc.delivery_breakdown(subtotal, commission, other, food, packaging, promo)
    return render(request, "free_tools/delivery.html", {"values": values, "errors": errors, "result": result})


def menu_price_calculator(request):
    errors = {}
    names = request.GET.getlist("ingredient")
    costs = request.GET.getlist("cost")
    rows = []
    for index in range(max(len(names), len(costs), 5)):
        rows.append({"name": names[index] if index < len(names) else "", "cost": costs[index] if index < len(costs) else ""})
    values = {"price": request.GET.get("price", ""), "target": request.GET.get("target", "")}
    result = None
    if request.GET:
        ingredients = []
        for index, row in enumerate(rows):
            if row["cost"].strip() == "":
                continue
            try:
                ingredients.append((row["name"].strip()[:80], calc.parse_decimal(row["cost"])))
            except ValueError:
                row["error"] = "Enter a valid cost."
                errors[f"cost{index}"] = True
        price = _read(request, "price", errors, minimum=Decimal("0.01"))
        target = _read(request, "target", errors, minimum=Decimal("1"), maximum=Decimal("99"))
        if not ingredients and not errors:
            errors["ingredients"] = "Add at least one ingredient cost."
        if not errors:
            result = calc.menu_pricing(calc.plate_cost(ingredients), price, target)
    return render(request, "free_tools/menu_price.html", {"rows": rows, "values": values, "errors": errors, "result": result})
