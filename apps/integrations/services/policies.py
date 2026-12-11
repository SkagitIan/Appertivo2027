from types import SimpleNamespace

from django.conf import settings

from apps.integrations.models import ProviderDataPolicy


class DataPolicyBlocked(PermissionError):
    pass


def require_provider_permission(provider, permission):
    policy = ProviderDataPolicy.objects.filter(provider=provider).first()
    if not policy and provider in {"google_places", "outscraper", "website", "serpapi"} and settings.APPERTIVO_INTERNAL_TOOL_MODE:
        # The Phase 1 workspace is intentionally internal. A production deployment must create
        # an explicit provider policy instead of relying on this local fallback.
        return SimpleNamespace(
            provider=provider,
            allow_query=True,
            allow_store_content=True,
            allow_ai_processing=True,
            allow_customer_display=True,
            allow_derived_retention=True,
            allow_indefinite_retention=True,
            retention_days=None,
            attribution={"google_places": "Google Maps", "outscraper": "Outscraper", "website": "Official restaurant website", "serpapi": "Google Search via SerpAPI"}.get(provider, provider),
        )
    if not policy or not getattr(policy, permission, False):
        raise DataPolicyBlocked(f"{provider} is blocked until {permission.replace('allow_', '').replace('_', ' ')} is explicitly permitted in provider policy.")
    if permission == "allow_store_content" and not policy.retention_days and not policy.allow_indefinite_retention:
        raise DataPolicyBlocked(f"{provider} is blocked until its content retention period is configured.")
    return policy
