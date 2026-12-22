"""Organization-scoped lookups for the signed-in owner app.

Every query here starts from the user's own organization memberships, so a user can never
reach another organization's restaurant or research jobs through these helpers.
"""
import logging

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.text import slugify

from apps.accounts.models import Organization, OrganizationMembership
from apps.integrations.services.policies import DataPolicyBlocked
from apps.integrations.models import ProviderDataPolicy
from apps.integrations.services.places import GooglePlacesService, IntegrationNotConfigured
from apps.restaurants.models import ExternalBusinessIdentity, Restaurant

from .billing import start_checkout
from .models import ToolSelection
from .tool_catalog import FREE_KEYS, FULL_TOOLKIT, PAID_KEYS

logger = logging.getLogger(__name__)


def user_restaurants(user):
    return Restaurant.objects.filter(organization__memberships__user=user).order_by("created_at", "pk")


def can_preview_prospects(user):
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_staff
        and (
            user.is_superuser
            or user.get_username().strip().lower() in settings.PROSPECT_PREVIEW_USERNAMES
        )
    )


def preview_restaurants(user):
    """Restaurant workspaces staff may inspect as prospects.

    A preview is deliberately narrower than "every restaurant staff can see".
    It includes workspaces created for an inactive owner, a venue that already
    has an outreach Prospect, or an organization with no membership yet. The
    last case keeps orphaned beta/prospect records recoverable without making
    staff impersonate an owner. Customer workspaces with an active member stay
    out of the switcher and continue to use the staff customer page.
    """
    if not can_preview_prospects(user):
        return Restaurant.objects.none()
    return (
        Restaurant.objects.filter(
            Q(created_by__is_active=False)
            | Q(venue__prospect__isnull=False)
            | Q(organization__memberships__isnull=True)
        )
        .exclude(organization__memberships__user__is_active=True)
        .exclude(pk__in=user_restaurants(user).values("pk"))
        .select_related("organization", "venue")
        .distinct()
        .order_by("name", "pk")
    )


def preview_restaurant_for_user(user, restaurant_id, *, include_customer=False):
    """Return an allowlisted workspace for a staff user.

    ``include_customer`` is only used by the explicit staff-console action.
    The normal dropdown remains limited to prospects and unclaimed workspaces.
    """
    try:
        restaurant_id = int(restaurant_id)
    except (TypeError, ValueError):
        return None
    allowed = preview_restaurants(user)
    if include_customer and can_preview_prospects(user):
        allowed = Restaurant.objects.exclude(pk__in=user_restaurants(user).values("pk")).select_related("organization", "venue")
    return allowed.filter(pk=restaurant_id).first()


def is_staff_preview(request):
    return bool(
        getattr(request, "user", None)
        and request.user.is_authenticated
        and can_preview_prospects(request.user)
        and getattr(request.user, "_staff_preview_restaurant", None) is not None
    )


def primary_restaurant(user):
    # Staff preview state is attached by StaffPreviewMiddleware for this
    # request. It is never consulted for background work or ordinary owners.
    preview = getattr(user, "_staff_preview_restaurant", None)
    if getattr(user, "is_staff", False) and preview is not None:
        return preview
    return user_restaurants(user).first()


class RestaurantAlreadyClaimed(Exception):
    pass


def _unique_org_slug(name):
    base = slugify(name)[:40] or "restaurant"
    slug = base
    while Organization.objects.filter(slug=slug).exists():
        slug = f"{base}-{get_random_string(6, 'abcdefghijklmnopqrstuvwxyz0123456789')}"
    return slug


def ensure_free_tools(organization):
    for key in FREE_KEYS:
        ToolSelection.objects.get_or_create(
            organization=organization, tool_key=key,
            defaults={"status": ToolSelection.Status.INCLUDED, "source": ToolSelection.Source.ACCOUNT},
        )


@transaction.atomic
def create_owner_restaurant(user, name, **fields):
    """Create the organization, owner membership, restaurant, and free-tool entitlements together."""
    organization = Organization.objects.create(name=name, slug=_unique_org_slug(name), created_by=user)
    OrganizationMembership.objects.create(organization=organization, user=user, role=OrganizationMembership.Role.OWNER)
    restaurant = Restaurant.objects.create(organization=organization, name=name, created_by=user, **fields)
    ensure_free_tools(organization)
    return restaurant


def claim_google_place(user, place_id, name):
    """Create the user's restaurant from a confirmed Google place. A place can belong to one account."""
    if ExternalBusinessIdentity.objects.filter(provider="google_places", external_id=place_id).exists():
        raise RestaurantAlreadyClaimed(place_id)
    try:
        with transaction.atomic():
            restaurant = create_owner_restaurant(user, name)
            GooglePlacesService().select_place(restaurant, place_id)
    except IntegrityError as exc:  # two accounts confirming the same place at once
        raise RestaurantAlreadyClaimed(place_id) from exc
    return restaurant


def link_google_place(restaurant, place_id):
    """Attach a confirmed Google place to a restaurant that was entered by hand. A place can belong to one account."""
    if ExternalBusinessIdentity.objects.filter(provider="google_places", external_id=place_id).exists():
        raise RestaurantAlreadyClaimed(place_id)
    try:
        with transaction.atomic():
            GooglePlacesService().select_place(restaurant, place_id)
    except IntegrityError as exc:
        raise RestaurantAlreadyClaimed(place_id) from exc
    return restaurant


def places_attribution():
    policy = ProviderDataPolicy.objects.filter(provider="google_places").first()
    return (policy.attribution if policy and policy.attribution else "Google Maps")


def google_identity(restaurant):
    return restaurant.external_identities.filter(provider="google_places").first()


def foundation_status(restaurant):
    """ready: stored Google data is on file. pending: linked but never loaded.
    stale: loaded before, but the stored copy passed its retention limit. manual: not linked to Google."""
    identity = google_identity(restaurant)
    if identity is None:
        return {"state": "manual"}
    snapshot = (
        restaurant.place_snapshots.filter(place_id=identity.external_id)
        .filter(Q(retention_expires_at__isnull=True) | Q(retention_expires_at__gt=timezone.now()))
        .first()
    )
    if snapshot:
        return {"state": "ready", "loaded_at": snapshot.retrieved_at, "keep_until": snapshot.retention_expires_at, "attribution": places_attribution()}
    if identity.last_retrieved_at:
        return {"state": "stale", "last_loaded_at": identity.last_retrieved_at}
    return {"state": "pending"}


FOUNDATION_FAILED = "We couldn't import your restaurant details yet. You can retry from My restaurant."


def load_foundation(restaurant, session_token=None):
    """Fetch Place Details once and store it. Repeat calls inside the cache window cost nothing."""
    identity = google_identity(restaurant)
    if identity is None:
        return False, "This restaurant isn't linked to Google Maps."
    try:
        GooglePlacesService().get_details(restaurant, identity.external_id, session_token=session_token)
    except (IntegrationNotConfigured, DataPolicyBlocked, requests.RequestException, ValueError) as exc:
        logger.warning("Foundation data load failed for restaurant %s (%s)", restaurant.pk, type(exc).__name__)
        return False, FOUNDATION_FAILED
    return True, "Foundation data saved."


def recent_activity(restaurant, limit=5):
    """What the owner did lately across the tools, newest first: [{"when", "text", "url_name"}]. Database reads only."""
    if restaurant is None:
        return []
    events = []
    for draft in restaurant.special_requests.filter(status="complete").exclude(ideas=[])[:limit]:
        events.append((draft.created_at, f"Found a special: {draft.ideas[0]['name']}", "app-specials"))
    for plan in restaurant.delivery_menu_plans.all()[:limit]:
        events.append((plan.approved_at, "Saved a delivery menu", "app-delivery"))
    for link in restaurant.organization.tracked_links.all()[:limit]:
        events.append((link.created_at, f"Created link \u201c{link.name}\u201d", "app-links"))
    from apps.market_data.models import AcquisitionRun

    for run in restaurant.acquisition_runs.filter(kind=AcquisitionRun.Kind.FULL, status__in=["complete", "partial"], finished_at__isnull=False)[:limit]:
        events.append((run.finished_at, "Competitive report finished", "app-competitive"))
    events.sort(key=lambda e: e[0], reverse=True)
    return [{"when": when, "text": text, "url_name": url} for when, text, url in events[:limit]]


def tool_statuses(organization):
    return {row.tool_key: row.status for row in organization.tool_selections.all()}


def save_tool_selections(organization, requested_paid_keys, prefilled_key=None):
    """Record the owner's paid choices (mock checkout) and make sure the free tools are included."""
    ensure_free_tools(organization)
    wanted = set(requested_paid_keys)
    if FULL_TOOLKIT["key"] in wanted:
        wanted |= set(PAID_KEYS)
    chosen = [key for key in PAID_KEYS if key in wanted]
    prefilled = set(PAID_KEYS) if prefilled_key == FULL_TOOLKIT["key"] else {prefilled_key}
    for key in chosen:
        source = ToolSelection.Source.SIGNUP_LINK if key in prefilled else ToolSelection.Source.SIGNUP_MODAL
        ToolSelection.objects.update_or_create(
            organization=organization, tool_key=key,
            defaults={"status": ToolSelection.Status.SELECTED, "source": source},
        )
    ToolSelection.objects.filter(organization=organization, status=ToolSelection.Status.SELECTED).exclude(tool_key__in=chosen).delete()
    return start_checkout(organization, chosen)
