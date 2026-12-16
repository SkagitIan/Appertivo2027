"""Account counts from existing business records and observed My Menu results."""
from datetime import timedelta

from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.activity.models import ActivityEvent
from apps.billing.models import Purchase
from apps.market_data.models import AcquisitionRun, AcquisitionTask
from apps.restaurants.models import Restaurant
from apps.workspace.models import Feedback


def snapshot(period):
    period = period if period in ("7", "30", "90", "all") else "30"
    users = User.objects.filter(is_staff=False, is_superuser=False)
    if period != "all":
        users = users.filter(date_joined__gte=timezone.now() - timedelta(days=int(period)))
    owned = Restaurant.objects.filter(organization__memberships__user_id=OuterRef("pk"),
                                      organization__memberships__role="owner", venue__isnull=False)
    runs = AcquisitionRun.objects.filter(initiated_by_id=OuterRef("pk"), kind="price",
                                          tasks__kind=AcquisitionTask.Kind.DISCOVER)
    outcomes = ActivityEvent.objects.filter(user_id=OuterRef("pk"), event_type="pricegap_result")
    purchases = Purchase.objects.filter(organization__memberships__user_id=OuterRef("pk"),
                                        organization__memberships__role="owner", paid=True, applied=True)
    stages_by_user = {
        "linked": owned, "scanned": runs, "paid": purchases,
        "finished": runs.filter(status__in=["complete", "partial"]),
        "matched": outcomes.filter(metadata__matched=True),
        "empty": outcomes.filter(metadata__matched=False),
        "failed": runs.filter(status__in=["failed", "blocked"]),
    }
    counts = users.aggregate(total=Count("pk"), **{
        key: Count("pk", filter=Exists(query)) for key, query in stages_by_user.items()
    })
    total = counts["total"]
    stages = []
    for key, label in (("total", "Signups"), ("linked", "Restaurant connected"), ("scanned", "Scan started"),
                       ("finished", "Scan finished"), ("matched", "Saw matches"), ("paid", "Paid accounts")):
        n = counts[key]
        stages.append({"label": label, "n": n, "percent": round(100 * n / total, 1) if total else None})
    votes = Feedback.objects.filter(tool_key="pricecheck", area="Dish match", ref__regex=r"^[0-9]+$", user_id__in=users.values("pk"))
    return {"period": period, "stages": stages, "counts": counts,
            "votes": votes.aggregate(up=Count("pk", filter=Q(verdict="up")), down=Count("pk", filter=Q(verdict="down"))),
            "flags": votes.filter(verdict="down").select_related("organization")[:8]}
