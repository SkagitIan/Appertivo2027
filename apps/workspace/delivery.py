"""Delivery Comparisons: compare what an order leaves you across the delivery services you use.

Rates are typed in by the owner (they vary by plan and change); nothing is looked up or stored.
"""
from decimal import Decimal

from django.shortcuts import render

from apps.free_tools import calculators as calc

from .access import owner_app
from .navigation import nav_context
from .services import primary_restaurant

SLOTS = 3


def _read(request, name, errors, key, default=Decimal("0"), minimum=Decimal("0"), maximum=Decimal("100000")):
    raw = request.GET.get(name, "")
    if raw.strip() == "":
        return default
    try:
        return calc.parse_decimal(raw, minimum, maximum)
    except ValueError:
        errors[key] = "Enter a valid number."
        return default


@owner_app
def delivery_page(request):
    restaurant = primary_restaurant(request.user)
    name = restaurant.name if restaurant else ""
    errors = {}
    services = [{"name": request.GET.get(f"name{i}", ""), "commission": request.GET.get(f"commission{i}", ""), "fees": request.GET.get(f"fees{i}", "")} for i in range(SLOTS)]
    order = {key: request.GET.get(key, "") for key in ("subtotal", "food_cost", "packaging")}
    results = None
    if "subtotal" in request.GET:
        subtotal = _read(request, "subtotal", errors, "subtotal", default=None, minimum=Decimal("0.01"))
        if subtotal is None and "subtotal" not in errors:
            errors["subtotal"] = "Enter the order subtotal."
        food = _read(request, "food_cost", errors, "food_cost", maximum=Decimal("100"))
        packaging = _read(request, "packaging", errors, "packaging")
        computed = []
        for i, service in enumerate(services):
            if not service["commission"].strip() and not service["name"].strip():
                continue
            commission = _read(request, f"commission{i}", errors, f"commission{i}", maximum=Decimal("100"))
            fees = _read(request, f"fees{i}", errors, f"fees{i}", maximum=Decimal("100"))
            if f"commission{i}" in errors or f"fees{i}" in errors:
                service["error"] = "Enter a valid percentage."
            computed.append((service["name"].strip()[:60] or f"Service {i + 1}", commission, fees))
        if not computed and not errors:
            errors["services"] = "Add at least one delivery service."
        if not errors:
            results = []
            for label, commission, fees in computed:
                results.append({"name": label, **calc.delivery_breakdown(subtotal, commission, fees, food, packaging, Decimal("0"))})
            results.sort(key=lambda r: r["keep"], reverse=True)
    context = {
        "restaurant_name": name or "Your restaurant", "avatar_initial": (name or request.user.get_username() or "A")[:1].upper(),
        **nav_context("delivery"), "services": services, "order": order, "errors": errors, "results": results,
    }
    return render(request, "workspace/delivery.html", context)
