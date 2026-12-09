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
