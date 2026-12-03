from datetime import timedelta
from urllib.parse import urlparse

from django.utils import timezone

from apps.competitive_analysis.models import DataCoverage, EvidenceRecord, RestaurantProfile, RestaurantSource
from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.website_research import RestaurantWebsiteResearch


SOCIAL_HOSTS = {"facebook.com", "www.facebook.com", "instagram.com", "www.instagram.com", "tiktok.com", "www.tiktok.com", "youtube.com", "www.youtube.com", "x.com", "www.x.com"}


def classify_source(url, anchor_text=""):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    text = f"{parsed.path} {parsed.query} {anchor_text}".lower()
    if host in SOCIAL_HOSTS:
        return "social_media"
    if any(word in text for word in ("reserv", "book-a-table", "opentable", "resy")):
        return "reservation"
    if any(word in text for word in ("order", "toasttab", "doordash", "ubereats", "grubhub", "chownow", "clover")):
        return "online_ordering"
    if any(word in text for word in ("menu", "food", "drink")):
        return "menu"
    return "official_website"


def discover_restaurant_sources(restaurant, *, job=None):
    now = timezone.now()
    coverage, _ = DataCoverage.objects.update_or_create(
        restaurant=restaurant, job=job, domain="digital_presence",
        defaults={"attempted": True, "source_discovered": bool(restaurant.website), "freshness_at": now},
    )
    if not restaurant.website:
        coverage.content_accessible = False
        coverage.extraction_succeeded = False
        coverage.missing_fields = ["official_website"]
        coverage.limitation = "Google Places did not provide an official website URL."
        coverage.save(update_fields=["content_accessible", "extraction_succeeded", "missing_fields", "limitation", "freshness_at", "updated_at"])
        return []
    policy = require_provider_permission("website", "allow_store_content")
    discovered = RestaurantWebsiteResearch().discover_public_sources(restaurant.website, research_job_id=job.pk if job else None)
    sources = []
    for url, source_type, anchor_text in discovered:
        source, _ = RestaurantSource.objects.update_or_create(
            restaurant=restaurant, source_type=source_type, url=url,
            defaults={
                "provider": "website", "status": "discovered", "is_authoritative": source_type in {"official_website", "menu", "online_ordering", "reservation"},
                "metadata": {"anchor_text": anchor_text[:300]}, "last_checked_at": now,
                "expires_at": now + timedelta(days=policy.retention_days) if policy.retention_days else None,
            },
        )
        sources.append(source)
    evidence = EvidenceRecord.objects.create(
        restaurant=restaurant, provider="website", source_type="source_discovery", source_url=restaurant.website,
        domain="digital_presence", observed_at=now, extraction_method="bounded_html_link_discovery",
        classification=EvidenceRecord.Classification.OBSERVED, fact_key="discovered_sources",
        fact_value=[{"url": source.url, "source_type": source.source_type, "is_authoritative": source.is_authoritative} for source in sources],
        may_store_content=policy.allow_store_content, may_send_to_ai=policy.allow_ai_processing,
        may_show_in_report=policy.allow_customer_display, may_retain_derived=policy.allow_derived_retention,
        attribution=policy.attribution, expires_at=now + timedelta(days=policy.retention_days) if policy.retention_days else None,
    )
    profile, _ = RestaurantProfile.objects.get_or_create(restaurant=restaurant)
    profile.digital_presence = {
        "official_website": restaurant.website,
        "sources": [{"type": source.source_type, "url": source.url, "authoritative": source.is_authoritative} for source in sources],
        "evidence_ids": [evidence.pk],
        "classification": "observed",
    }
    profile.save(update_fields=["digital_presence", "updated_at"])
    coverage.content_accessible = True
    coverage.extraction_succeeded = bool(sources)
    coverage.required_fields_available = ["official_website", "source_urls"] if sources else ["official_website"]
    coverage.missing_fields = [] if sources else ["source_urls"]
    coverage.evidence_quality = "provider_policy_permitted"
    coverage.save(update_fields=["content_accessible", "extraction_succeeded", "required_fields_available", "missing_fields", "evidence_quality", "freshness_at", "updated_at"])
    return sources
