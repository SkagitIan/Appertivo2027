"""Export and delete a person's account data. Shared market data (venues, reviews of public businesses) is not personal and stays."""
from django.db import transaction
from django.utils import timezone

from .models import Organization


def _organizations(user):
    return Organization.objects.filter(memberships__user=user).distinct()


def export_account(user):
    """A JSON-ready dict of what we hold about this account and the organizations it belongs to."""
    orgs = []
    for org in _organizations(user):
        restaurants = []
        for r in org.restaurants.all():
            restaurants.append({
                "name": r.name, "address": r.address, "city": r.city, "region": r.region, "cuisine": r.cuisine, "website": r.website,
                "special_drafts": [{"created": s.created_at.isoformat(), "ingredients": s.ingredients, "notes": s.notes, "ideas": s.ideas} for s in r.special_requests.all()],
                "saved_specials": [{"name": s.name, "description": s.description, "price": str(s.price or ""), "tags": s.tags, "saved": s.created_at.isoformat()} for s in r.saved_specials.all()],
                "delivery_plans": [{"saved": p.approved_at.isoformat(), "items": [{"name": i.recommendation.name, "included": i.included, "price": str(i.final_price) if i.final_price is not None else None} for i in p.items.select_related("recommendation")]} for p in r.delivery_menu_plans.all()],
            })
        orgs.append({
            "name": org.name, "restaurants": restaurants,
            "tools": [{"tool": t.tool_key, "status": t.status} for t in org.tool_selections.all()],
            "tracked_links": [{"name": l.name, "destination": l.destination_url, "code": l.code, "active": l.is_active, "created": l.created_at.isoformat(),
                               "visits": [{"at": c.clicked_at.isoformat(), "source": c.source} for c in l.clicks.all()]} for l in org.tracked_links.all()],
        })
    return {"exported_at": timezone.now().isoformat(), "account": {"email": user.email, "name": user.display_name, "joined": user.date_joined.isoformat()}, "organizations": orgs}


@transaction.atomic
def delete_account(user):
    """Delete the user. Organizations where they are the only member go with their restaurants, links and drafts."""
    for org in list(_organizations(user)):
        if org.memberships.exclude(user=user).exists():
            org.memberships.filter(user=user).delete()
        else:
            org.delete()
    user.delete()
