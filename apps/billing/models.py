from django.db import models


class BillingAccount(models.Model):
    """What an organization has paid for. Written only by the Stripe webhook / checkout return (`fulfil.py`), never from a form."""

    class Monitoring(models.TextChoices):
        NONE = "none", "None"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Payment failed (Stripe is retrying)"
        CANCELED = "canceled", "Canceled"

    organization = models.OneToOneField("accounts.Organization", on_delete=models.CASCADE, related_name="billing")
    stripe_customer_id = models.CharField(max_length=64, blank=True, db_index=True)
    access_until = models.DateTimeField(null=True, blank=True)  # end of the 30-day pass
    monitoring_status = models.CharField(max_length=12, choices=Monitoring.choices, default=Monitoring.NONE)
    stripe_subscription_id = models.CharField(max_length=64, blank=True, db_index=True)
    monitoring_until = models.DateTimeField(null=True, blank=True)  # end of the paid period
    cancel_at_period_end = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Billing for {self.organization}"


class Purchase(models.Model):
    """One Stripe Checkout Session. A public purchase has no organization until the buyer creates or signs in to an account and claims it."""

    class Plan(models.TextChoices):
        ONE_TIME = "one_time", "30-day pass"
        MONTHLY = "monthly", "Monitoring (monthly)"

    stripe_session_id = models.CharField(max_length=120, unique=True)
    plan = models.CharField(max_length=12, choices=Plan.choices)
    organization = models.ForeignKey("accounts.Organization", null=True, blank=True, on_delete=models.SET_NULL, related_name="purchases")
    email = models.CharField(max_length=254, blank=True)
    paid = models.BooleanField(default=False)
    claim_emailed = models.BooleanField(default=False)  # the "finish setting up" email with the claim link was sent
    applied = models.BooleanField(default=False)  # the pass days or subscription were added to an organization's BillingAccount
    amount_total = models.PositiveIntegerField(null=True, blank=True)  # cents
    currency = models.CharField(max_length=8, blank=True)
    stripe_customer_id = models.CharField(max_length=64, blank=True)
    stripe_subscription_id = models.CharField(max_length=64, blank=True)
    subscription_status = models.CharField(max_length=24, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.get_plan_display()} {self.stripe_session_id[:14]}"


class StripeEvent(models.Model):
    """Every webhook event seen, so a retry is never applied twice."""

    event_id = models.CharField(max_length=80, unique=True)
    type = models.CharField(max_length=80)
    received_at = models.DateTimeField(auto_now_add=True)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-id"]
