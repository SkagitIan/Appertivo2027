"""What an organization may use. One place to ask; nothing here calls Stripe."""
from django.conf import settings
from django.utils import timezone

ACTIVE_STATUSES = ("active", "past_due")  # past_due: the card failed and Stripe is still retrying; access stays until it gives up


def _account(organization):
    from .models import BillingAccount

    return BillingAccount.objects.filter(organization=organization).first()


def monitoring_active(organization):
    account = _account(organization)
    return bool(account and account.monitoring_status in ACTIVE_STATUSES)


def pass_active(organization):
    account = _account(organization)
    return bool(account and account.access_until and account.access_until > timezone.now())


def has_access(organization, user=None):
    """May this organization use Appertivo? Always yes while `BILLING_ENFORCED` is off (nothing is on sale), and for staff."""
    if not settings.BILLING_ENFORCED or (user is not None and user.is_staff):
        return True
    return pass_active(organization) or monitoring_active(organization)


def summary(organization):
    """For the Subscription page."""
    account = _account(organization)
    now = timezone.now()
    pass_until = account.access_until if account and account.access_until and account.access_until > now else None
    return {
        "account": account, "pass_until": pass_until, "monitoring": monitoring_active(organization),
        "monitoring_status": account.monitoring_status if account else "none", "monitoring_until": account.monitoring_until if account else None,
        "cancel_at_period_end": bool(account and account.cancel_at_period_end), "can_manage": bool(account and account.stripe_customer_id),
    }


def can_manage(user, organization):
    from apps.accounts.models import OrganizationMembership

    return OrganizationMembership.objects.filter(
        user=user, organization=organization, role=OrganizationMembership.Role.OWNER
    ).exists()
