"""Staff diagnostics for one acquisition run: what was fetched, what failed, and what each API call used."""
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from apps.ai_engine.models import AIRequest
from apps.integrations.models import IntegrationRequest
from apps.market_data.models import CrawlSnapshot, ExtractedMenu, MenuAsset, WebPage


def _money(value):
    return str(value) if value is not None else None


def venue_report(venue, since):
    crawl = CrawlSnapshot.objects.filter(venue=venue).first()
    menu = ExtractedMenu.objects.filter(venue=venue).first()
    return {
        "venue": venue.name,
        "website": venue.website,
        "crawl": crawl and {
            "start_url": crawl.start_url, "status": crawl.status, "page_count": crawl.page_count,
            "credits_used": crawl.credits_used, "failed_urls": crawl.failed_urls, "robots_blocked": crawl.robots_blocked,
            "error": crawl.error,
        },
        "pages": [
            {"url": p.url, "kind": p.kind, "status_code": p.status_code, "chars": len(p.markdown), "title": p.title[:120]}
            for p in WebPage.objects.filter(venue=venue).order_by("kind", "url")
        ],
        "assets": [
            {"url": a.source_url, "status": a.status, "bytes": a.byte_size, "type": a.content_type, "error": a.error}
            for a in MenuAsset.objects.filter(venue=venue)
        ],
        "menu": menu and {
            "status": menu.status, "items": menu.items.count(), "pages_used": menu.pages_used,
            "images_used": menu.images_used, "coverage_notes": menu.coverage_notes, "ai_requests": menu.ai_requests,
        },
    }


def usage_report(since, until):
    ai = AIRequest.objects.filter(created_at__gte=since, created_at__lte=until).order_by("created_at")
    integrations = IntegrationRequest.objects.filter(started_at__gte=since, started_at__lte=until)
    totals = defaultdict(lambda: {"calls": 0, "estimated_cost_usd": Decimal("0"), "unknown_cost_calls": 0})
    for row in integrations:
        bucket = totals[f"{row.provider} {row.operation} {row.status}"]
        bucket["calls"] += 1
        if row.estimated_cost_usd is None:
            bucket["unknown_cost_calls"] += 1
        else:
            bucket["estimated_cost_usd"] += row.estimated_cost_usd
    return {
        "ai_requests": [
            {"request_id": r.request_id, "model": r.model, "category": r.task_category, "status": r.status,
             "input_summary": r.input_summary, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
             "estimated_cost_usd": _money(r.estimated_cost_usd), "duration_ms": r.duration_ms, "error": r.error_message[:200]}
            for r in ai
        ],
        "integration_totals": {key: {**value, "estimated_cost_usd": str(value["estimated_cost_usd"])} for key, value in sorted(totals.items())},
    }


def run_report(run):
    until = run.finished_at or timezone.now()
    venue_ids = {run.subject_id} | set(run.tasks.exclude(venue=None).values_list("venue_id", flat=True))
    entries = run.competitor_set.entries.order_by("rank") if run.competitor_set_id else []
    return {
        "run_id": run.pk,
        "competitors": [
            {"rank": e.rank, "name": e.ai_name, "address": e.ai_address, "match_status": e.match_status,
             "match_score": _money(e.match_score), "distance_meters": e.distance_meters}
            for e in entries
        ],
        "venues": [venue_report(v, run.started_at) for v in run.subject.__class__.objects.filter(pk__in=venue_ids).order_by("name")],
        "usage": usage_report(run.started_at, until),
    }


def _places_summary(venue):
    data = venue.places_normalized or {}
    hours = data.get("regular_opening_hours") or {}
    return {
        "rating": data.get("rating"), "user_rating_count": data.get("user_rating_count"),
        "price_level": data.get("price_level"), "price_range": data.get("price_range"),
        "primary_type": data.get("primary_type") or venue.primary_type, "types": data.get("types", []),
        "hours": hours.get("weekdayDescriptions", []), "service_attributes": data.get("service_attributes", {}),
        "editorial_summary": (data.get("editorial_summary") or {}).get("text", ""),
    }


def _float(value):
    return float(value) if value is not None else None


def platform_data(venue, listing):
    reviews = venue.reviews.filter(provider=listing.platform).order_by("-published_at")
    return {
        "platform": listing.platform, "status": listing.status, "url": listing.url, "listed_name": listing.listed_name,
        "rating": _float(listing.rating), "review_count": listing.review_count, "ranking": listing.ranking_text,
        "note": listing.note, "fetched_at": listing.fetched_at.isoformat(),
        "reviews": [
            {"rating": _float(r.rating), "published_at": r.published_at.isoformat() if r.published_at else None,
             "text": r.text[:1500], "has_owner_response": bool(r.owner_response)}
            for r in reviews
        ],
    }


def region_profile_data(region):
    from apps.market_data.models import RegionalProfile

    profile = RegionalProfile.objects.filter(region=region).first() if region else None
    if profile is None:
        return None
    return {
        "created_at": profile.created_at.isoformat(), "model": profile.model, "area_summary": profile.area_summary,
        "trade_area": profile.trade_area,
        "findings": [
            {"section": f.section, "title": f.title, "detail": f.detail, "dishes": f.dishes, "venues": f.venues_named,
             "months": f.months, "evidence_date": f.evidence_date, "source_urls": f.source_urls, "basis": f.basis}
            for f in profile.findings.all()
        ],
    }


def venue_data(venue):
    menu = ExtractedMenu.objects.filter(venue=venue).first()
    return {
        "name": venue.name, "address": venue.address, "website": venue.website,
        "latitude": float(venue.latitude) if venue.latitude is not None else None,
        "longitude": float(venue.longitude) if venue.longitude is not None else None,
        "places": _places_summary(venue),
        "reviews": [
            {"rating": float(r.rating) if r.rating is not None else None, "published_at": r.published_at.isoformat() if r.published_at else None,
             "text": r.text[:1500], "has_owner_response": bool(r.owner_response)}
            for r in venue.reviews.filter(provider="outscraper").order_by("-published_at")
        ],
        "platforms": [platform_data(venue, listing) for listing in venue.platform_listings.all()],
        "social_profiles": [
            {"platform": p.platform, "handle": p.handle, "url": p.url, "source": p.source}
            for p in venue.social_profiles.all()
        ],
        "menu": menu and {
            "status": menu.status, "extracted_at": menu.extracted_at.isoformat(),
            "items": [
                {"name": i.name, "category": i.category, "price_text": i.price_text,
                 "price_min": str(i.price_min) if i.price_min is not None else None,
                 "price_max": str(i.price_max) if i.price_max is not None else None, "description": i.description[:200]}
                for i in menu.items.all()
            ],
        },
        "search_results": [
            {"query": s.query, "engine": s.engine, "position": s.position, "title": s.title, "link": s.link,
             "snippet": s.snippet[:300], "source": s.source, "published": s.published_text}
            for s in venue.search_results.order_by("query", "position")
        ],
    }


def run_data(run):
    """Everything acquisition saved for a run's subject and competitors: the input the analysis phase reads."""
    from apps.market_data.models import Region

    competitor_ids = list(run.tasks.exclude(venue=None).exclude(venue_id=run.subject_id).values_list("venue_id", flat=True).distinct())
    subject = run.subject
    region = Region.objects.filter(city=subject.city, region=subject.region or "", country_code=subject.country_code or "").first()
    return {
        "run_id": run.pk,
        "subject": venue_data(run.subject),
        "competitors": [venue_data(v) for v in run.subject.__class__.objects.filter(pk__in=competitor_ids).order_by("name")],
        "region_profile": region_profile_data(region),
        "region_search_results": [
            {"query": s.query, "position": s.position, "title": s.title, "link": s.link, "snippet": s.snippet[:300], "source": s.source}
            for s in (region.search_results.order_by("query", "position") if region else [])
        ],
    }
