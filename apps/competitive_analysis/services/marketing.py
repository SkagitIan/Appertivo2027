from datetime import timedelta

from django.utils import timezone

from apps.competitive_analysis.models import EvidenceRecord, MarketingActivity
from apps.competitive_analysis.services.policies import require_provider_permission


def save_marketing_activity(restaurant, *, activity_type, title, description="", source_url="", starts_at=None, ends_at=None, recurrence="", terms="", provider="website"):
    """Persist one structured, source-linked public marketing observation."""
    policy = require_provider_permission(provider, "allow_store_content")
    if not policy.allow_derived_retention:
        raise PermissionError(f"{provider} is not permitted to retain derived marketing observations.")
    observed_at = timezone.now()
    expires_at = observed_at + timedelta(days=policy.retention_days) if policy.retention_days else None
    evidence = EvidenceRecord.objects.create(
        restaurant=restaurant, provider=provider, source_type="marketing_activity", source_url=source_url,
        domain="marketing", observed_at=observed_at, extraction_method="structured_observation",
        classification=EvidenceRecord.Classification.OBSERVED, fact_key="marketing_activity",
        fact_value={"activity_type": activity_type, "title": title, "description": description, "starts_at": starts_at.isoformat() if starts_at else None, "ends_at": ends_at.isoformat() if ends_at else None, "recurrence": recurrence, "terms": terms},
        may_store_content=policy.allow_store_content, may_send_to_ai=policy.allow_ai_processing,
        may_show_in_report=policy.allow_customer_display, may_retain_derived=policy.allow_derived_retention,
        attribution=policy.attribution, expires_at=expires_at,
    )
    return MarketingActivity.objects.create(
        restaurant=restaurant, evidence=evidence, activity_type=activity_type, title=title,
        description=description, source_url=source_url, starts_at=starts_at, ends_at=ends_at,
        recurrence=recurrence, terms=terms, observed_at=observed_at, expires_at=expires_at,
    )
