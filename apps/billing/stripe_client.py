"""The only place that talks to Stripe. Card details never touch this server: Stripe Checkout collects them.

Use configured products or explicit prices. Resolve prices only on checkout or an explicit catalog check.
Tests replace `client()`; nothing here runs against Stripe in tests.
"""
from django.conf import settings
from django.urls import reverse

AMOUNTS = {"one_time": 3900, "monthly": 2900}
PLAN_MODES = {"one_time": "payment", "monthly": "subscription"}


class BillingUnavailable(Exception):
    """Billing isn't switched on (a key or Price ID is missing). The message is safe to show."""


def _test_catalog():
    return settings.STRIPE_SECRET_KEY.startswith(("sk_test_", "rk_test_")) and bool(
        settings.STRIPE_TEST_PROD_MON or settings.STRIPE_TEST_PROD_SUB)


def price_id(plan):
    if _test_catalog():
        return ""  # Never mix explicit live prices into the sandbox catalog.
    return {"one_time": settings.STRIPE_PRICE_ONE_TIME, "monthly": settings.STRIPE_PRICE_MONTHLY}.get(plan, "")


def display_price(plan):
    return f"${AMOUNTS[plan] // 100}"


def product_id(plan):
    if _test_catalog():
        # Railway's MON product has a single-payment USD price, despite its dashboard name.
        return {"one_time": settings.STRIPE_TEST_PROD_MON, "monthly": settings.STRIPE_TEST_PROD_SUB}.get(plan, "")
    return {"one_time": settings.STRIPE_PROD_1TIME, "monthly": settings.STRIPE_PROD_SUB_ID}.get(plan, "")


def configured(plan=None):
    if not settings.STRIPE_CATALOG_READY:
        return False
    if not settings.STRIPE_SECRET_KEY.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_")):
        return False
    if plan is None:
        return any(configured(key) for key in PLAN_MODES)
    return price_id(plan).startswith("price_") or product_id(plan).startswith("prod_")


def plain(obj):
    """stripe-python 17 returns StripeObjects, not dicts."""
    return obj if isinstance(obj, dict) else obj.to_dict()


def _matches(price, plan):
    product = price.get("product")
    if isinstance(product, dict):
        if not product.get("active"):
            return False
        product = product["id"]
    if product_id(plan) and product != product_id(plan):
        return False
    if not (price.get("active") and price.get("currency") == "usd" and price.get("unit_amount") == AMOUNTS[plan]
            and price.get("billing_scheme") == "per_unit" and not price.get("transform_quantity")
            and not price.get("custom_unit_amount")):
        return False
    recurring = price.get("recurring")
    if plan == "one_time":
        return price.get("type") == "one_time" and not recurring
    return bool(price.get("type") == "recurring" and recurring and recurring.get("interval") == "month"
                and recurring.get("interval_count") == 1 and recurring.get("usage_type") == "licensed"
                and not recurring.get("trial_period_days"))


def resolve_price(plan):
    """Fail closed if the configured account has no unique matching active price."""
    if not configured(plan):
        raise BillingUnavailable("Payments aren't switched on yet.")
    prices = client().v1.prices
    if price_id(plan):
        candidates = [plain(prices.retrieve(price_id(plan), params={"expand": ["product"]}))]
    else:
        page = prices.list(params={"product": product_id(plan), "active": True, "limit": 100,
                                   "expand": ["data.product"]})
        candidates = (plain(price) for price in page.auto_paging_iter())
    matches = [price["id"] for price in candidates if _matches(price, plan)]
    if len(matches) != 1:
        raise BillingUnavailable("This plan is unavailable. Please contact support.")
    return matches[0]


def belongs_to_pricegap(obj):
    """Shared Stripe sandboxes can send events for other applications."""
    app = (obj.get("metadata") or {}).get("application")
    if app or any(product_id(plan) for plan in PLAN_MODES):
        return app == "pricegap"
    return True  # Legacy explicit-price installations have untagged sessions.


def client():
    if not settings.STRIPE_SECRET_KEY.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_")):
        raise BillingUnavailable("Payments aren't switched on yet.")
    import stripe

    return stripe.StripeClient(settings.STRIPE_SECRET_KEY, max_network_retries=2)


def _url(name):
    if _test_catalog() and settings.RAILWAY_PUBLIC_DOMAIN:
        return "https://" + settings.RAILWAY_PUBLIC_DOMAIN + reverse(name)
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
    metadata = {"plan": plan, "application": "pricegap"}
    params = {
        "mode": mode, "line_items": [{"price": resolve_price(plan), "quantity": 1}], "allow_promotion_codes": True,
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
    session = plain(client().v1.checkout.sessions.retrieve(session_id, params={"expand": ["subscription"]}))
    if not belongs_to_pricegap(session):
        raise BillingUnavailable("Unknown checkout session.")
    return session


def portal_url(customer_id, action="manage", subscription_id=""):
    params = {"customer": customer_id, "return_url": _url("app-subscription")}
    if action == "card":
        params["flow_data"] = {"type": "payment_method_update"}
    elif action == "cancel":
        params["flow_data"] = {"type": "subscription_cancel", "subscription_cancel": {"subscription": subscription_id}}
    return client().v1.billing_portal.sessions.create(params=params)["url"]
