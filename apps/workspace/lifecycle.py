"""Getting-started emails: a nudge a day after signup if no tool has been tried, and a check-in after a week.

Reads the database and sends mail; no provider calls and nothing is charged. Each kind is sent once per user
(`LifecycleEmail`), only to accounts created on or after `LIFECYCLE_EMAILS_SINCE`, never to staff or to people who
unsubscribed, and only while the email is still timely (the window below), so a late deploy never sends stale mail.
"""
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.core import signing
from django.urls import reverse
from django.utils import timezone

from apps.accounts.emails import send_templated_email
from apps.accounts.models import User
from .models import LifecycleEmail
from .services import primary_restaurant, recent_activity

SALT = "lifecycle-unsubscribe"
# kind -> (earliest age, latest age, subject)
KINDS = {
    "first_tool": (timedelta(hours=24), timedelta(days=4), "Try one free tool today"),
    "week_one": (timedelta(days=7), timedelta(days=11), "How is Appertivo going?"),
}


def unsubscribe_token(user):
    return signing.dumps(user.pk, salt=SALT)


def user_from_token(token):
    try:
        return User.objects.filter(pk=signing.loads(token, salt=SALT, max_age=60 * 60 * 24 * 365)).first()
    except signing.BadSignature:
        return None


def _since():
    return datetime.fromisoformat(settings.LIFECYCLE_EMAILS_SINCE).replace(tzinfo=dt_timezone.utc)


def _wants(user, kind, now):
    low, high, _ = KINDS[kind]
    age = now - user.date_joined
    if not (low <= age <= high):
        return False
    restaurant = primary_restaurant(user)
    activity = recent_activity(restaurant, limit=3) if restaurant else []
    if kind == "first_tool":
        return not activity  # anyone who already tried a tool does not need a nudge
    return True


def due(now=None):
    """[(user, kind)] that should get an email now, oldest accounts first."""
    now = now or timezone.now()
    since = _since()
    users = User.objects.filter(is_active=True, is_staff=False, lifecycle_emails_off=False, date_joined__gte=since).exclude(email="")
    sent = set(LifecycleEmail.objects.values_list("user_id", "kind"))
    out = []
    for user in users.order_by("date_joined"):
        for kind in KINDS:
            if (user.pk, kind) not in sent and _wants(user, kind, now):
                out.append((user, kind))
    return out


def _context(user, kind):
    restaurant = primary_restaurant(user)
    activity = recent_activity(restaurant, limit=5) if restaurant else []
    site = settings.SITE_URL
    unsubscribe = f"{site}{reverse('lifecycle-unsubscribe', args=[unsubscribe_token(user)])}"
    return {
        "first_name": (user.display_name or "").split(" ")[0],
        "has_restaurant": restaurant is not None,
        "activity": [a["text"] for a in activity],
        "app_url": f"{site}/app/", "onboarding_url": f"{site}/app/onboarding/",
        "specials_url": f"{site}/app/specials/", "links_url": f"{site}/app/links/", "delivery_url": f"{site}/app/delivery/",
        "unsubscribe_url": unsubscribe,
    }


def send_due(now=None, limit=None, dry_run=False):
    """Send what is due (capped). Returns the list of (email, kind) handled."""
    limit = settings.LIFECYCLE_EMAILS_MAX_PER_RUN if limit is None else limit
    handled = []
    for user, kind in due(now)[:limit]:
        if not dry_run:
            context = _context(user, kind)
            ok = send_templated_email(user.email, KINDS[kind][2], kind, context,
                                      headers={"List-Unsubscribe": f"<{context['unsubscribe_url']}>"})
            if not ok:
                continue  # try again next hour while the email is still timely
            LifecycleEmail.objects.get_or_create(user=user, kind=kind)
        handled.append((user.email, kind))
    return handled
