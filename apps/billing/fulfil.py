"""Turn Stripe objects into access. Every function takes plain Stripe dicts and is safe to run twice (webhook retries, the success page and the webhook both fire)."""
import logging
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Organization

from .models import BillingAccount, Purchase, StripeEvent

logger = logging.getLogger(__name__)

STATUS_MAP = {"active": "active", "trialing": "active", "past_due": "past_due", "canceled": "canceled", "unpaid": "canceled", "incomplete_expired": "canceled"}


def _when(epoch):
    return datetime.fromtimestamp(int(epoch), tz=dt_timezone.utc) if epoch else None


def period_end(subscription):
    """Where the paid period ends. Current Stripe API versions keep it on the subscription items; older ones on the subscription itself."""
    items = ((subscription.get("items") or {}).get("data")) or []
    epoch = (items[0].get("current_period_end") if items else None) or subscription.get("current_period_end")
    return _when(epoch)


def _org(pk):
    return Organization.objects.filter(pk=int(pk)).first() if str(pk or "").isdigit() else None


def _paid(session):
    return session.get("payment_status") in ("paid", "no_payment_required")


def _subscription_object(session):
    sub = session.get("subscription")
    if isinstance(sub, dict):
        return sub
    if sub:
        try:
            from . import stripe_client

            return stripe_client.plain(stripe_client.client().v1.subscriptions.retrieve(sub))
        except Exception as error:  # the subscription webhook will fill the rest in
            from apps.activity.errors import report_error

            report_error(error, "billing.read_subscription")
    return None


@transaction.atomic
def record_checkout_session(session):
    """Store (or update) the Purchase for a Checkout Session, and apply it when it is paid and its organization is known. Returns the Purchase."""
    metadata = session.get("metadata") or {}
    plan = metadata.get("plan") or ("monthly" if session.get("mode") == "subscription" else "one_time")
    details = session.get("customer_details") or {}
    sub_id = session.get("subscription") if isinstance(session.get("subscription"), str) else (session.get("subscription") or {}).get("id", "")
    purchase, _ = Purchase.objects.select_for_update().get_or_create(stripe_session_id=session["id"], defaults={"plan": plan})
    purchase.plan = plan
    purchase.email = (details.get("email") or session.get("customer_email") or purchase.email or "")[:254]
    purchase.paid = purchase.paid or _paid(session)
    purchase.amount_total = session.get("amount_total")
    purchase.currency = session.get("currency") or ""
    purchase.stripe_customer_id = session.get("customer") if isinstance(session.get("customer"), str) else purchase.stripe_customer_id
    purchase.stripe_subscription_id = sub_id or ""
    if plan == "monthly" and purchase.paid and sub_id:
        sub = _subscription_object(session)
        if sub:
            purchase.subscription_status = sub.get("status", "") or ""
            purchase.period_end = period_end(sub)
            purchase.cancel_at_period_end = bool(sub.get("cancel_at_period_end"))
    if purchase.organization_id is None:
        purchase.organization = _org(session.get("client_reference_id") or metadata.get("organization_id"))
    purchase.save()
    if purchase.paid and purchase.organization_id:
        apply_purchase(purchase)
    elif purchase.paid:
        send_claim_email(purchase)
    return purchase


CLAIM_SALT = "billing-claim"


def claim_token(purchase):
    from django.core import signing

    return signing.dumps(purchase.stripe_session_id, salt=CLAIM_SALT)


def purchase_from_token(token, max_age=60 * 60 * 24 * 30):
    from django.core import signing

    try:
        session_id = signing.loads(token, salt=CLAIM_SALT, max_age=max_age)
    except signing.BadSignature:
        return None
    return Purchase.objects.filter(stripe_session_id=session_id).first()


def send_claim_email(purchase):
    """A public buyer may sign up in another browser, or never come back: email a link that attaches the payment to whichever account they open it from. Once per purchase."""
    if purchase.claim_emailed or not purchase.email or purchase.organization_id:
        return
    from apps.accounts.emails import send_templated_email

    url = f"{settings.SITE_URL.rstrip('/')}/billing/claim/{claim_token(purchase)}/"
    if send_templated_email(purchase.email, "Your Appertivo payment: finish setting up", "claim_purchase", {"claim_url": url, "plan": purchase.get_plan_display()}):
        purchase.claim_emailed = True
        purchase.save(update_fields=["claim_emailed"])


@transaction.atomic
def apply_purchase(purchase):
    """Add what the purchase bought to its organization, once."""
    if purchase.applied or not purchase.paid or purchase.organization_id is None:
        return
    account, _ = BillingAccount.objects.select_for_update().get_or_create(organization=purchase.organization)
    if purchase.stripe_customer_id and not account.stripe_customer_id:
        account.stripe_customer_id = purchase.stripe_customer_id
    if purchase.plan == "one_time":
        start = max(timezone.now(), account.access_until or timezone.now())  # a second pass adds to the first
        account.access_until = start + timedelta(days=settings.BILLING_PASS_DAYS)
    else:
        account.stripe_subscription_id = purchase.stripe_subscription_id
        account.monitoring_status = STATUS_MAP.get(purchase.subscription_status or "active", "active")
        account.monitoring_until = purchase.period_end
        account.cancel_at_period_end = purchase.cancel_at_period_end
    account.save()
    purchase.applied = True
    purchase.save(update_fields=["applied"])


def claim(purchase, organization):
    """A public buyer signed in: attach the purchase to their organization. Returns False when it already belongs to another one."""
    if purchase.organization_id not in (None, organization.pk):
        return False
    purchase.organization = organization
    purchase.save(update_fields=["organization"])
    apply_purchase(purchase)
    return True


@transaction.atomic
def sync_subscription(subscription):
    """A `customer.subscription.*` event: keep status, period end and cancel-at-period-end current."""
    status = STATUS_MAP.get(subscription.get("status", ""), "none")
    end = period_end(subscription)
    sub_id, customer = subscription.get("id", ""), subscription.get("customer") if isinstance(subscription.get("customer"), str) else ""
    account = (BillingAccount.objects.select_for_update().filter(stripe_subscription_id=sub_id).first() if sub_id else None)
    if account is None and customer:
        account = BillingAccount.objects.select_for_update().filter(stripe_customer_id=customer).first()
    if account is None:
        org = _org((subscription.get("metadata") or {}).get("organization_id"))
        account = BillingAccount.objects.select_for_update().filter(organization=org).first() if org else None
    if account is not None and (account.stripe_subscription_id in ("", sub_id)):
        account.stripe_subscription_id = sub_id
        account.monitoring_status = status
        account.monitoring_until = end or account.monitoring_until
        account.cancel_at_period_end = bool(subscription.get("cancel_at_period_end"))
        if customer and not account.stripe_customer_id:
            account.stripe_customer_id = customer
        account.save()
    # A purchase nobody has claimed yet keeps the latest state so the claim applies it.
    Purchase.objects.filter(stripe_subscription_id=sub_id, applied=False).update(
        subscription_status=subscription.get("status", ""), period_end=end, cancel_at_period_end=bool(subscription.get("cancel_at_period_end")))


HANDLERS = {
    "checkout.session.completed": lambda obj: record_checkout_session(obj),
    "checkout.session.async_payment_succeeded": lambda obj: record_checkout_session({**obj, "payment_status": "paid"}),
    "customer.subscription.created": lambda obj: sync_subscription(obj),
    "customer.subscription.updated": lambda obj: sync_subscription(obj),
    "customer.subscription.deleted": lambda obj: sync_subscription({**obj, "status": "canceled"}),
}


def handle_event(event):
    """Apply one verified event once. Unknown event types are recorded and ignored."""
    record, created = StripeEvent.objects.get_or_create(event_id=event["id"], defaults={"type": event["type"]})
    if not created:
        return "duplicate"
    handler = HANDLERS.get(event["type"])
    if handler is None:
        return "ignored"
    try:
        handler(event["data"]["object"])
    except Exception as error:
        record.error = f"{type(error).__name__}: {str(error)[:250]}"
        record.save(update_fields=["error"])
        record.delete()  # let Stripe's retry run it again
        raise
    return "applied"
