"""Checkout (public and from inside the app), the return page, the customer portal and the Stripe webhook."""
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.accounts.models import OrganizationMembership
from apps.accounts.ratelimit import rate_limit

from . import access, fulfil, stripe_client
from .models import Purchase

logger = logging.getLogger(__name__)
PENDING_KEY = "pending_purchase"


def user_organization(user):
    if not user.is_authenticated:
        return None
    membership = OrganizationMembership.objects.filter(user=user).select_related("organization").order_by("created_at").first()
    return membership.organization if membership else None


def claim_pending(request):
    """A visitor paid before they had an account: once they have an organization, attach the purchase. Called from the signed-in app."""
    session_id = request.session.get(PENDING_KEY)
    organization = user_organization(request.user)
    if not session_id or organization is None:
        return
    purchase = Purchase.objects.filter(stripe_session_id=session_id).first()
    if purchase is None or purchase.paid is False:
        return  # the webhook has not recorded it yet; try again on the next page
    request.session.pop(PENDING_KEY, None)
    if fulfil.claim(purchase, organization):
        messages.success(request, "Your payment is on your account. Thank you.")


@require_POST
@rate_limit("billing_buy", 10, 3600)
def buy(request, plan):
    """Start Checkout. Works signed out (claimed after sign-up) and signed in (tied to the organization)."""
    if plan not in stripe_client.PLAN_MODES:
        return HttpResponseBadRequest("Unknown plan")
    organization = user_organization(request.user)
    back = "app-subscription" if request.user.is_authenticated else "home"
    if organization is not None and plan == "monthly" and access.monitoring_active(organization):
        messages.info(request, "Monitoring is already on. Use Manage plan to change it.")
        return redirect("app-subscription")
    try:
        url = stripe_client.create_checkout(plan, organization=organization, email=request.user.email if request.user.is_authenticated else "")
    except stripe_client.BillingUnavailable as unavailable:
        messages.info(request, str(unavailable))
        return redirect(back)
    except Exception as error:  # Stripe down, bad key, bad Price ID: never a stack trace for the owner
        logger.error("Checkout could not start for %s: %s", plan, type(error).__name__)
        messages.error(request, "We couldn't start checkout. Nothing was charged. Please try again in a minute.")
        return redirect(back)
    return redirect(url)


def done(request):
    """Where Stripe sends the buyer after paying. Reads the session from Stripe (not from the URL), records it, and attaches it to the account or asks them to make one."""
    session_id = (request.GET.get("session_id") or "")[:120]
    if not session_id.startswith("cs_"):
        return redirect("home")
    try:
        purchase = fulfil.record_checkout_session(stripe_client.retrieve_session(session_id))
    except Exception as error:
        logger.error("Could not read checkout session: %s: %s", type(error).__name__, str(error)[:300])
        messages.error(request, "We couldn't confirm your payment just now. If you were charged, it will appear on your account shortly.")
        return redirect("app-subscription" if request.user.is_authenticated else "home")
    organization = user_organization(request.user)
    if organization is not None:
        if fulfil.claim(purchase, organization):
            messages.success(request, "Payment received. Thank you.")
            return redirect("app-pricecheck")
        messages.error(request, "That payment already belongs to another account.")
        return redirect("app-subscription")
    request.session[PENDING_KEY] = session_id
    return render(request, "billing/done.html", {"purchase": purchase, "signed_in": request.user.is_authenticated})


def claim_link(request, token):
    """The link in the payment email. Signed in with an account: attach the payment. Otherwise remember it and send them to sign up (or log in), where it attaches by itself."""
    purchase = fulfil.purchase_from_token(token)
    if purchase is None:
        messages.error(request, "That link isn't valid any more. Write to us and we'll sort it out.")
        return redirect("contact")
    request.session[PENDING_KEY] = purchase.stripe_session_id
    organization = user_organization(request.user)
    if organization is not None:
        claim_pending(request)
        return redirect("app-pricecheck")
    if request.user.is_authenticated:
        return redirect("onboarding")  # signed in, no restaurant yet: it attaches once they finish
    messages.info(request, "Your payment is saved. Create your account (or log in) and it attaches automatically.")
    return redirect("signup")


def canceled(request):
    messages.info(request, "No problem. You weren't charged.")
    return redirect("app-subscription" if request.user.is_authenticated else "home")


@login_required
@require_POST
@rate_limit("billing_portal", 10, 3600)
def portal(request):
    organization = user_organization(request.user)
    account = getattr(organization, "billing", None) if organization is not None else None
    if not access.can_manage(request.user, organization):
        return HttpResponse(status=403)
    if account is None or not account.stripe_customer_id:
        messages.info(request, "There's no plan to manage yet.")
        return redirect("app-subscription")
    action = request.POST.get("action", "manage")
    if action not in ("manage", "card", "cancel"):
        return HttpResponseBadRequest()
    if action == "cancel" and (not account.stripe_subscription_id or account.cancel_at_period_end
                               or account.monitoring_status not in access.ACTIVE_STATUSES):
        return redirect("app-subscription")
    try:
        return redirect(stripe_client.portal_url(account.stripe_customer_id, action, account.stripe_subscription_id))
    except Exception as error:
        logger.error("Portal could not open: %s: %s", type(error).__name__, str(error)[:300])
        messages.error(request, "We couldn't open the plan manager. Please try again in a minute.")
        return redirect("app-subscription")


@csrf_exempt
@require_POST
def webhook(request):
    """Stripe calls this. The body is trusted only after its signature checks out against `STRIPE_WEBHOOK_SECRET`."""
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse(status=404)
    import stripe

    try:
        event = stripe.Webhook.construct_event(request.body, request.META.get("HTTP_STRIPE_SIGNATURE", ""), settings.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponseBadRequest("bad signature")
    event = stripe_client.plain(event)
    if event["type"] in fulfil.HANDLERS and not stripe_client.belongs_to_pricegap(event["data"]["object"]):
        return HttpResponse(status=200)
    try:
        fulfil.handle_event(event)
    except Exception as error:
        logger.error("Stripe event %s failed: %s: %s", event.get("id"), type(error).__name__, str(error)[:300])
        return HttpResponse(status=500)  # Stripe retries
    return HttpResponse(status=200)
