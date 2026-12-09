"""Create the provider data policies the market data pipeline needs. Never overwrites an existing policy.

    python manage.py ensure_market_data_policies            # 30-day retention for each
    python manage.py ensure_market_data_policies --days 14

Retention periods are the product owner's choice and have not been reviewed against each provider's terms.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand

from apps.integrations.models import ProviderDataPolicy

NOTE = ("Created by ensure_market_data_policies. The retention period was chosen by the product owner; "
        "it has not been reviewed against this provider's current terms. Review before launch.")

POLICIES = {
    "outscraper": {
        "attribution": "Google reviews via Outscraper",
        "policy_reference": "https://outscraper.com/terms-of-service/",
        "allow_ai_processing": False,
    },
    "website": {
        # Public pages of the restaurant's own website, fetched with Firecrawl. Menu extraction sends them to OpenAI.
        "attribution": "Official restaurant website",
        "policy_reference": "https://www.firecrawl.dev/terms-of-service",
        "allow_ai_processing": True,
    },
    "serpapi": {
        "attribution": "Google Search via SerpAPI",
        "policy_reference": "https://serpapi.com/legal",
        "allow_ai_processing": False,
    },
}


class Command(BaseCommand):
    help = "Create Google Places, Outscraper, website and SerpAPI data policies if missing. Never overwrites existing ones."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30, help="Retention period for stored content (each provider).")

    def handle(self, *args, days, **options):
        if days < 1:
            self.stderr.write("--days must be at least 1.")
            return
        call_command("ensure_google_places_policy", days=days, stdout=self.stdout)
        for provider, extra in POLICIES.items():
            _, created = ProviderDataPolicy.objects.get_or_create(
                provider=provider,
                defaults={
                    "allow_query": True,
                    "allow_store_content": True,
                    "allow_customer_display": False,
                    "allow_derived_retention": False,
                    "allow_indefinite_retention": False,
                    "retention_days": days,
                    "notes": NOTE,
                    **extra,
                },
            )
            if created:
                self.stdout.write(f"Created {provider} policy with {days}-day retention.")
            else:
                self.stdout.write(f"A {provider} policy already exists; left unchanged.")
