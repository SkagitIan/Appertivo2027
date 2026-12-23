"""Read-only catalog verification. Never print keys, IDs or customer data."""
from django.core.management.base import BaseCommand, CommandError

from apps.billing import stripe_client as stripe


class Command(BaseCommand):
    help = "Check both Appertivo prices with Stripe without initiating checkout."

    def handle(self, **options):
        missing = []
        for plan in stripe.PLAN_MODES:
            label = f"{plan} {stripe.display_price(plan)} USD"
            try:
                stripe.resolve_price(plan)
            except Exception as exc:
                missing.append(plan)
                self.stderr.write(f"{label} unavailable ({getattr(exc, 'code', None) or type(exc).__name__})")
            else:
                self.stdout.write(f"{label} verified")
        if missing:
            raise CommandError("Check the Stripe account, API mode and active prices for " + ", ".join(missing))
