"""Observed My Menu results and owner ratings of individual price pairs."""
from django.core import signing
from django.db import DatabaseError, transaction
from django.http import Http404

from apps.activity.errors import report_error
from apps.activity.models import ActivityEvent
from apps.restaurants.models import Restaurant
from apps.workspace.models import Feedback

SALT = "pricegap.dish-pair"


def prepare(user, restaurant, context):
    if user.is_staff or user.is_superuser or not restaurant.venue_id or context["running"] or context["waiting_on_model"]:
        return
    if context["has_results"]:
        votes = dict(Feedback.objects.filter(user=user, organization=restaurant.organization, tool_key="pricecheck",
                                            area="Dish match", ref=str(restaurant.pk)).values_list("subject", "verdict"))
        # The report can contain cached peer dicts. Never put a user's token in the shared copy.
        for row in context["rows"]:
            row["peers"] = [dict(p) for p in row["peers"]]
            for peer in row["peers"]:
                if not peer["price"]:
                    continue
                subject = (f'{row["name"][:50]} ${row["price"]:.2f} vs {peer["venue"][:50]} · '
                           f'{peer["dish"][:50]} ${peer["price"]:.2f}')
                peer["rating"] = {"subject": subject, "vote": votes.get(subject, ""),
                                  "token": signing.dumps([user.pk, restaurant.pk, subject], salt=SALT)}
    elif not context["run"] or context["working"] or context["run"].status not in ("complete", "partial"):
        return
    # Record first exposure to each outcome only. Do not store menus or prices in analytics.
    try:
        event = dict(user=user, organization=restaurant.organization, restaurant=restaurant,
                     event_type="pricegap_result", metadata={"matched": context["has_results"]})
        if not ActivityEvent.objects.filter(**event).exists():
            ActivityEvent.objects.create(**event)
    except DatabaseError as error:
        report_error(error, "pricegap.result", restaurant_id=restaurant.pk)


@transaction.atomic
def rate(user, restaurant, token, verdict):
    try:
        owner_id, rid, subject = signing.loads(token, salt=SALT, max_age=86400)
    except (signing.BadSignature, ValueError, TypeError):
        raise Http404
    if user.pk != owner_id or rid != restaurant.pk or verdict not in ("up", "down") or user.is_staff:
        raise Http404
    # Serialize changes so a double tap cannot leave two votes.
    Restaurant.objects.select_for_update().get(pk=rid)
    key = dict(organization=restaurant.organization, user=user, tool_key="pricecheck", area="Dish match",
               ref=str(rid), subject=subject)
    Feedback.objects.filter(**key).delete()
    Feedback.objects.create(**key, verdict=verdict)
