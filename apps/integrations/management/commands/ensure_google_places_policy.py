from django.core.management.base import BaseCommand

from apps.integrations.models import ProviderDataPolicy

POLICY_URL = "https://developers.google.com/maps/documentation/places/web-service/policies"


class Command(BaseCommand):
    help = "Create the Google Places data policy (finite retention) if none exists. Never overwrites an existing policy."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30, help="Retention period for stored Google Places content.")

    def handle(self, *args, **options):
        policy, created = ProviderDataPolicy.objects.get_or_create(
            provider="google_places",
            defaults={
                "allow_query": True,
                "allow_store_content": True,
                "allow_customer_display": True,
                "allow_ai_processing": False,
                "allow_derived_retention": False,
                "allow_indefinite_retention": False,
                "retention_days": options["days"],
                "attribution": "Google Maps",
                "policy_reference": POLICY_URL,
                "notes": "Created by ensure_google_places_policy. The retention period was chosen by the product owner; "
                         "it has not been reviewed against Google's current terms. Review before launch.",
            },
        )
        if created:
            self.stdout.write(f"Created google_places policy with {options['days']}-day retention.")
        else:
            self.stdout.write("A google_places policy already exists; left unchanged.")
