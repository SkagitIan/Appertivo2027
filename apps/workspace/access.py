from functools import wraps

from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.http import Http404
from django.shortcuts import redirect

from .services import user_restaurants


def owner_app(view):
    """Signed-in owner pages. Owners without a restaurant finish onboarding first; staff are exempt."""

    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if request.session.get("pending_purchase"):  # paid before signing up: attach it as soon as there is an organization
            from apps.billing.views import claim_pending

            claim_pending(request)
        if not request.user.is_staff and not user_restaurants(request.user).exists():
            return redirect("onboarding")
        return view(request, *args, **kwargs)

    return wrapped


def staff_tool(view):
    """A built tool that only staff can use while PriceGap is the one owner product (`STAFF_ONLY_TOOLS`). 404 for owners, like the staff pages."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if settings.STAFF_ONLY_TOOLS and not request.user.is_staff:
            raise Http404("Not found")
        return view(request, *args, **kwargs)

    return wrapped
