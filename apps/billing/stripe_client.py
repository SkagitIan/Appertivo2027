"""The only place that talks to Stripe. Card details never touch this server: Stripe Checkout collects them.

Keys and Price IDs come from the environment (`STRIPE_SECRET_KEY`, `STRIPE_PRICE_ONE_TIME`, `STRIPE_PRICE_MONTHLY`, `STRIPE_WEBHOOK_SECRET`).
Tests replace `client()`; nothing here runs against Stripe in tests.
"""
from django.conf import settings
from django.urls import reverse

PLAN_MODES = {"one_time": "payment", "monthly": "subscription"}


class BillingUnavailable(Exception):
    """Billing isn't switched on (a key or Price ID is missing). The message is safe to show."""


def price_id(plan):
    return {"one_time": settings.STRIPE_PRICE_ONE_TIME, "monthly": settings.STRIPE_PRICE_MONTHLY}.get(plan, "")


def configured(plan=None):
    if not settings.STRIPE_SECRET_KEY:
        return False
    return bool(price_id(plan)) if plan else bool(settings.STRIPE_PRICE_ONE_TIME or settings.STRIPE_PRICE_MONTHLY)


def client():
    if not settings.STRIPE_SECRET_KEY:
        raise BillingUnavailable("Payments aren't switched on yet.")
    import stripe

    return stripe.StripeClient(settings.STRIPE_SECRET_KEY, max_network_retries=2)


def _url(name):
    return settings.SITE_URL + reverse(name)


def ensure_customer(organization, email):
    """The organization's Stripe customer, created once and remembered."""
    from .models import BillingAccount

    account, _ = BillingAccount.objects.get_or_create(organization=organization)
    if account.stripe_customer_id:
        return account.stripe_customer_id
    customer = client().v1.customers.create(params={"email": email, "name": organization.name[:200], "metadata": {"organization_id": str(organization.pk)}})
    account.stripe_customer_id = customer["id"]
    account.save(update_fields=["stripe_customer_id", "updated_at"])
    return account.stripe_customer_id


def create_checkout(plan, *, organization=None, email=""):
    """A Checkout Session for the plan; returns its hosted-page URL. With an organization the purchase is tied to it; without, it is claimed after sign-in."""
    if plan not in PLAN_MODES:
        raise BillingUnavailable("Unknown plan.")
    if not configured(plan):
        raise BillingUnavailable("Payments aren't switched on yet.")
    mode = PLAN_MODES[plan]
    metadata = {"plan": plan}
    params = {
        "mode": mode, "line_items": [{"price": price_id(plan), "quantity": 1}], "allow_promotion_codes": True,
        "success_url": _url("billing-done") + "?session_id={CHECKOUT_SESSION_ID}",
        "cancel_url": _url("billing-canceled"),
    }
    if organization is not None:
        metadata["organization_id"] = str(organization.pk)
        params["client_reference_id"] = str(organization.pk)
        params["customer"] = ensure_customer(organization, email)
    elif mode == "payment":
        params["customer_creation"] = "always"  # subscriptions always create a customer; one-time payments need to ask
    params["metadata"] = metadata
    if mode == "subscription":
        params["subscription_data"] = {"metadata": metadata}
    else:
        params["payment_intent_data"] = {"metadata": metadata}
    session = client().v1.checkout.sessions.create(params=params)
    return session["url"]


def retrieve_session(session_id):
    return client().v1.checkout.sessions.retrieve(session_id, params={"expand": ["subscription"]})


def portal_url(customer_id):
    session = client().v1.billing_portal.sessions.create(params={"customer": customer_id, "return_url": _url("app-subscription")})
    return session["url"]
