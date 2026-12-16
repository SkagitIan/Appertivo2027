"""Sending and scheduling. Only staff-approved prospects are ever sent, never past the daily cap, never to a blocked address,
never without a postal address and an unsubscribe link in the footer."""
from datetime import datetime, timedelta

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMessage
from django.utils import timezone

from .events import record
from .models import DoNotContact, Prospect

SALT = "prospect-unsubscribe"


def _setting(name):
    return settings.PROSPECTS[name]


def unsubscribe_url(prospect):
    return f"{settings.SITE_URL.rstrip('/')}/p/unsubscribe/{signing.dumps(prospect.pk, salt=SALT)}/"


def prospect_from_token(token):
    try:
        return Prospect.objects.filter(pk=signing.loads(token, salt=SALT)).first()
    except signing.BadSignature:
        return None


def footer(prospect):
    return f"\n\n--\n{_setting('POSTAL_ADDRESS')}\nDon't want these? One click and you won't hear from us again: {unsubscribe_url(prospect)}\n"


def full_text(prospect):
    return prospect.body.rstrip() + footer(prospect)


def blocked(email):
    return bool(email) and DoNotContact.objects.filter(email=email.strip().lower()).exists()


def problem(prospect, *, test=False):
    """Why this prospect cannot be sent right now, or "" when it can."""
    if not test and settings.EMAIL_BACKEND.endswith("console.EmailBackend"):
        return "Email service is not configured. Set EMAIL_HOST or CLOUDFLARE_API_KEY before sending from the app."
    if not _setting("POSTAL_ADDRESS").strip():
        return "Set PROSPECTS_POSTAL_ADDRESS first: a postal address is required in every marketing email."
    if not prospect.subject.strip() or not prospect.body.strip():
        return "The subject and body are empty."
    if not prospect.email:
        return "There is no email address."
    if test:
        return ""
    if blocked(prospect.email):
        return "That address asked not to be contacted."
    if prospect.status in (Prospect.Status.SENT, Prospect.Status.SIGNED_UP, Prospect.Status.DNC):
        return "Already handled."
    return ""


def sent_today():
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return Prospect.objects.filter(sent_how="app", sent_at__gte=start).count()


def _message(prospect, to):
    sender = _setting("FROM_EMAIL") or settings.DEFAULT_FROM_EMAIL
    return EmailMessage(prospect.subject, full_text(prospect), sender, [to], reply_to=[settings.CONTACT_EMAIL],
                        headers={"List-Unsubscribe": f"<{unsubscribe_url(prospect)}>"})


def send_test(prospect, to):
    """The exact email, to the staff member's own address. Does not change the prospect."""
    why = problem(prospect, test=True)
    if why:
        return why
    message = _message(prospect, to)
    message.subject = "[TEST] " + message.subject
    message.send()
    record(prospect, "email_tested", source="app")
    return ""


def send_now(prospect, *, respect_cap=True):
    """Send one email. Returns "" on success, else the reason it was not sent."""
    why = problem(prospect)
    if why:
        return why
    if respect_cap and sent_today() >= _setting("MAX_PER_DAY"):
        return f"Today's limit of {_setting('MAX_PER_DAY')} is used up."
    try:
        _message(prospect, prospect.email).send()
    except Exception as error:
        from apps.activity.errors import report_error

        report_error(error, "prospects.send", prospect=prospect.pk)
        prospect.send_error = f"{type(error).__name__}: {str(error)[:200]}"
        prospect.save(update_fields=["send_error", "updated_at"])
        return prospect.send_error
    prospect.status, prospect.sent_at, prospect.sent_how, prospect.send_error, prospect.scheduled_for = Prospect.Status.SENT, timezone.now(), "app", "", None
    prospect.save()
    record(prospect, "email_sent", source="app", metadata={"to_domain": prospect.email.rsplit("@", 1)[-1] if "@" in prospect.email else ""})
    return ""


def in_window(now=None):
    hour = timezone.localtime(now).hour
    return _setting("SEND_START_HOUR") <= hour < _setting("SEND_END_HOUR")


def send_due(now=None):
    """Periodic job: send approved emails whose time has come, inside the sending hours, up to the daily cap. Returns how many went out."""
    now = now or timezone.now()
    if not in_window(now) or not _setting("POSTAL_ADDRESS").strip():
        return 0
    sent = 0
    for prospect in Prospect.objects.filter(status=Prospect.Status.APPROVED, scheduled_for__lte=now).order_by("scheduled_for")[:20]:
        if sent_today() >= _setting("MAX_PER_DAY"):
            break
        if send_now(prospect) == "":
            sent += 1
    return sent


def schedule(prospects, per_day, *, start=None):
    """Approve prospects and spread them over the sending window, `per_day` a day, starting now (if inside the window) or the next window.
    Prospects with no address or on the blocked list are skipped. Returns (scheduled, skipped with reasons)."""
    per_day = max(1, min(int(per_day), _setting("MAX_PER_DAY")))
    first_hour, last_hour = _setting("SEND_START_HOUR"), _setting("SEND_END_HOUR")
    local_now = timezone.localtime(start)
    day = local_now.replace(hour=first_hour, minute=0, second=0, microsecond=0)
    if local_now.hour >= last_hour - 1:
        day += timedelta(days=1)
    gap = timedelta(hours=last_hour - first_hour) / per_day
    scheduled, skipped, slot = 0, [], 0
    for prospect in prospects:
        why = problem(prospect)
        if why:
            skipped.append((prospect, why))
            continue
        when = day + gap * slot
        if when < local_now:
            when = local_now + timedelta(minutes=2 * (slot + 1))
        prospect.status, prospect.scheduled_for = Prospect.Status.APPROVED, when
        prospect.save(update_fields=["status", "scheduled_for", "updated_at"])
        scheduled += 1
        slot += 1
        if slot >= per_day:
            slot, day = 0, day + timedelta(days=1)
    return scheduled, skipped


def block(prospect, reason="blocked by staff"):
    if prospect.email:
        DoNotContact.objects.get_or_create(email=prospect.email.strip().lower(), defaults={"reason": reason[:120]})
    prospect.status, prospect.scheduled_for = Prospect.Status.DNC, None
    prospect.save(update_fields=["status", "scheduled_for", "updated_at"])
