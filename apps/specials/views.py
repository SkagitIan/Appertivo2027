from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.workspace.access import owner_app
from apps.workspace.menu_source import restaurant_menu
from apps.workspace.navigation import nav_context
from apps.workspace.services import primary_restaurant

from .services import SpecialsRefused, generate_specials, requests_today, _limit


@owner_app
def page(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    history = list(restaurant.special_requests.exclude(ideas=[])[:6])
    menu = restaurant_menu(restaurant)
    left = max(0, _limit("MAX_PER_DAY", 10) - requests_today(restaurant.organization))
    return render(request, "workspace/specials/specials.html", {
        "restaurant": restaurant, "restaurant_name": restaurant.name, "current": history[0] if history else None, "history": history[1:],
        "menu_source": menu["source"], "menu_count": len(menu["items"]), "drafts_left": left,
        "prefill": request.session.pop("specials_prefill", ""), **nav_context("specials"),
    })


@owner_app
@require_POST
@rate_limit("specials", 30, 3600)
def generate(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return redirect("onboarding")
    ingredients, notes = request.POST.get("ingredients", ""), request.POST.get("notes", "")
    try:
        record, reused = generate_specials(restaurant, ingredients, notes, user=request.user)
    except SpecialsRefused as refusal:
        request.session["specials_prefill"] = ingredients[:1200]
        messages.error(request, str(refusal))
    except Exception:  # provider or schema trouble: logged by the gateway, owner keeps their text
        request.session["specials_prefill"] = ingredients[:1200]
        messages.error(request, "We couldn't draft specials just now. Your list is still here; try again in a minute.")
    else:
        messages.success(request, "Here are your ideas again." if reused else "Three ideas, ready to adjust.")
    return redirect("app-specials")
