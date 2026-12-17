"""Owner pages for the stored PriceGap insight views."""

from django.shortcuts import redirect, render

from apps.workspace.access import owner_app
from apps.workspace.navigation import nav_context
from apps.workspace.services import primary_restaurant

from apps.workspace import subscription

from . import insights, owner


def _base(request, active, **extra):
    restaurant = primary_restaurant(request.user)
    return {"restaurant": restaurant, "restaurant_name": restaurant.name if restaurant else "Your restaurant",
            "plans": subscription.plans(), **nav_context(active, request.user), **extra}


@owner_app
def neighborhood(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    has_access = owner.can_use(restaurant, request.user)
    snapshot = insights.neighborhood_snapshot(restaurant) if has_access else {"available": False}
    return render(request, "workspace/neighborhood.html", _base(request, "neighborhood", snapshot=snapshot,
                                                                 has_access=has_access))


@owner_app
def opportunities(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    has_access = owner.can_use(restaurant, request.user)
    data = insights.menu_opportunities(restaurant) if has_access else {"available": False}
    return render(request, "workspace/opportunities.html", _base(request, "opportunities", data=data,
                                                                  has_access=has_access))
