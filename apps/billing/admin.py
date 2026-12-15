from django.contrib import admin

from .models import BillingAccount, Purchase, StripeEvent


@admin.register(BillingAccount)
class BillingAccountAdmin(admin.ModelAdmin):
    list_display = ("organization", "access_until", "monitoring_status", "monitoring_until", "cancel_at_period_end", "updated_at")
    list_filter = ("monitoring_status",)
    search_fields = ("organization__name", "stripe_customer_id", "stripe_subscription_id")


@admin.register(Purchase)
class PurchaseAdmin(admin.ModelAdmin):
    list_display = ("stripe_session_id", "plan", "email", "organization", "paid", "applied", "amount_total", "created_at")
    list_filter = ("plan", "paid", "applied")
    search_fields = ("email", "stripe_session_id", "organization__name")


@admin.register(StripeEvent)
class StripeEventAdmin(admin.ModelAdmin):
    list_display = ("event_id", "type", "received_at")
    search_fields = ("event_id", "type")
