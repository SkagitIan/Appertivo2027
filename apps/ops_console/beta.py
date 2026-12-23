"""Operator-only preparation and a read-only, revocable Appertivo snapshot."""
import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.integrations.services.places import GooglePlacesService
from apps.market_data.services.venues import upsert_from_search
from apps.price_check import owner, services
from apps.restaurants.models import ExternalBusinessIdentity
from apps.workspace.services import create_owner_restaurant

from .models import BetaPreview

LOOKUP = "ops.beta.location"
LINK = "ops.beta.report"


def budget():
    configured = settings.MARKET_DATA.get("RUN_BUDGET_USD")
    return min(Decimal(configured or "2"), Decimal("2"))


def prepare(params):
    step = params.get("step", "plan")
    if step == "plan":
        return {"search_calls": 1, "collection_budget_usd": str(budget()),
                "competitors": settings.MARKET_DATA["PRICE_CHECK_MAX_COMPETITORS"],
                "matching": "Up to two separate capped Appertivo matching calls. Unknown unit costs may not count toward budget."}
    if step == "find":
        name, address = (params[k].strip() for k in ("name", "address"))
        if not name or not address or len(name) > 200 or len(address) > 300:
            raise ValueError("Supply the restaurant name and street address.")
        places = GooglePlacesService().search_text(f"{name}, {address}", max_results=5)
        return [{"name": p["displayName"]["text"], "address": p["formattedAddress"],
                 "selection": signing.dumps(p, salt=LOOKUP, compress=True)}
                for p in places if p.get("id") and p.get("formattedAddress") and
                (p.get("displayName") or {}).get("text") and p.get("businessStatus") != "CLOSED_PERMANENTLY"]
    if step == "start":
        return start(signing.loads(params["selection"], salt=LOOKUP, max_age=900))
    if step == "rerun":
        return rerun(params["id"])
    if step == "revoke_all":
        return {"revoked": BetaPreview.objects.filter(revoked=False).update(revoked=True)}
    preview = BetaPreview.objects.select_related("run__restaurant").get(pk=params["id"])
    if step == "revoke":
        preview.revoked = True
        preview.save(update_fields=["revoked"])
        return {"revoked": True}
    if step != "status":
        raise ValueError("Unknown beta step.")
    return status(preview)


@transaction.atomic
def start(place):
    if ExternalBusinessIdentity.objects.filter(provider="google_places", external_id=place["id"]).exists():
        raise ValueError("This place already has an owner.")
    venue = upsert_from_search(place)
    # Serialize retries for this venue without reserving the real owner's listing.
    type(venue).objects.select_for_update().get(pk=venue.pk)
    now = timezone.now()
    existing = BetaPreview.objects.filter(run__subject=venue, revoked=False, expires_at__gt=now).order_by("-pk").first()
    if existing:
        return {"id": existing.pk, "reused": True}
    email = f"beta-{uuid4().hex}@example.invalid"
    user = get_user_model().objects.create_user(username=email, email=email, password=None,
                                                is_active=False, lifecycle_emails_off=True)
    restaurant = create_owner_restaurant(user, venue.name, venue=venue, address=venue.address, website=venue.website)
    run = services.start(restaurant, preview_venue=venue, budget_usd=budget())
    preview = BetaPreview.objects.create(run=run, expires_at=now + timedelta(days=14))
    return {"id": preview.pk, "run": run.pk, "restaurant": restaurant.pk, "account": email}


@transaction.atomic
def rerun(preview_id):
    """Keep the original report frozen. Retrying the same request reuses its successor."""
    source = BetaPreview.objects.select_for_update().get(pk=preview_id)
    if not source.snapshot or source.revoked or source.expires_at <= timezone.now():
        raise ValueError("A current, finished report is required.")
    venue = source.run.subject
    if ExternalBusinessIdentity.objects.filter(provider="google_places", external_id=venue.google_place_id).exists():
        raise ValueError("This place already has an owner.")
    newer = BetaPreview.objects.filter(run__subject=venue, pk__gt=source.pk).order_by("-pk").first()
    if newer:
        return {"id": newer.pk, "run": newer.run_id, "reused": True}
    restaurant = source.run.restaurant
    if restaurant.venue_id != venue.pk or restaurant.created_by.is_active:
        raise ValueError("The beta account has changed.")
    run = services.start(restaurant, preview_venue=venue, budget_usd=budget())
    preview = BetaPreview.objects.create(run=run, expires_at=timezone.now() + timedelta(days=14))
    return {"id": preview.pk, "run": run.pk, "restaurant": restaurant.pk}


def status(preview):
    if preview.revoked or preview.expires_at <= timezone.now():
        return {"state": "closed"}
    run = preview.run
    if run.status not in ("complete", "partial"):
        return {"state": run.status}
    if not preview.snapshot:
        report = owner.report(run.restaurant)
        if report["working"]:
            return {"state": "matching"}
        if not report["rows"]:
            return {"state": "needs_review", "left_out": report["left_out"]}
        data = {key: report[key] for key in ("rows", "left_out", "searched", "below", "inline", "above")}
        data.update(name=run.restaurant.name, partial=run.status == "partial")
        preview.snapshot = json.loads(json.dumps(data, cls=DjangoJSONEncoder))
        preview.save(update_fields=["snapshot"])
    token = signing.Signer(salt=LINK).sign(str(preview.pk))
    return {"state": run.status, "dishes": len(preview.snapshot["rows"]), "expires": preview.expires_at,
            "path": reverse("beta-report", args=[token])}


@require_safe
@never_cache
def report_page(request, token):
    try:
        pk = int(signing.Signer(salt=LINK).unsign(token))
    except (signing.BadSignature, ValueError):
        raise Http404
    preview = get_object_or_404(BetaPreview, pk=pk, revoked=False, expires_at__gt=timezone.now())
    if not preview.snapshot:
        raise Http404
    response = render(request, "prospects/beta.html", {"report": preview.snapshot, "expires": preview.expires_at})
    response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response["Referrer-Policy"] = "no-referrer"
    return response
