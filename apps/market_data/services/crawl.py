"""Website crawl lane (Firecrawl).

At most FIRECRAWL_MAX_ACTIVE_JOBS crawls run at once across the whole system (plan limit: 2).
A crawl is started, then checked back on: a signed webhook triggers the check in production,
and a slow backup poll covers local development and missed webhooks.
"""
import hashlib
from datetime import timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.firecrawl import FirecrawlService
from apps.integrations.services.provider_errors import ProviderError
from apps.market_data.models import AcquisitionTask, CrawlSnapshot, WebPage
from apps.market_data.services.outcomes import CostTally, Done, StopTask, Wait
from apps.market_data.services.pages import classify_page
from apps.market_data.services.social import collect_social_links

Kind = AcquisitionTask.Kind
Status = AcquisitionTask.Status
SLOT_LOCK_KEY = 7302


def _setting(name):
    return settings.MARKET_DATA[name]


def sha256(value):
    return hashlib.sha256(value.encode("utf-8", "ignore")).hexdigest()


def crawl_start_url(website):
    """The page Google lists for the restaurant, without query string or fragment.

    Chains list a location page (e.g. /restaurant/cap-sante/); starting at the domain root would crawl the whole chain.
    """
    parsed = urlparse(website)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path or '/'}"


def active_crawl_count():
    """Crawls that hold a Firecrawl job right now (started and not finished), across every run."""
    return AcquisitionTask.objects.filter(kind=Kind.CRAWL).exclude(remote_job_id="").exclude(status__in=list(AcquisitionTask.TERMINAL)).count()


def _fresh_snapshot(venue, start_url):
    return venue.crawls.filter(status=CrawlSnapshot.Status.COMPLETED, start_url=start_url, expires_at__gt=timezone.now()).first()


def _queue_menu(task):
    from apps.market_data.services.runner import add_task

    add_task(task.run, Kind.MENU, venue=task.venue, priority=task.priority + 5)


def webhook_url():
    base = settings.FIRECRAWL_WEBHOOK_BASE_URL
    return f"{base}{reverse('market-data-firecrawl-webhook')}" if base else None


def run_crawl(task):
    venue = task.venue
    start_url = crawl_start_url(venue.website)
    if not start_url:
        return Done(Status.SKIPPED, "No website listed for this business.")
    if task.remote_job_id:
        return _check_crawl(task)
    require_provider_permission("website", "allow_store_content")
    if not task.run.force_refresh:
        snapshot = _fresh_snapshot(venue, start_url)
        if snapshot:
            collect_social_links(venue)
            _queue_menu(task)
            return Done(Status.CACHED, f"Reused crawl from {snapshot.started_at:%b %d} ({snapshot.page_count} pages).")
    other = AcquisitionTask.objects.filter(kind=Kind.CRAWL, venue=venue).exclude(pk=task.pk).exclude(remote_job_id="").exclude(status__in=list(AcquisitionTask.TERMINAL)).exists()
    if other:
        return Wait(_setting("CRAWL_SLOT_RETRY_SECONDS"), "Another run is crawling this site; will reuse its pages.")
    service = FirecrawlService()
    limit = _setting("CRAWL_PAGE_LIMIT")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SLOT_LOCK_KEY])
        if active_crawl_count() >= settings.FIRECRAWL_MAX_ACTIVE_JOBS:
            return Wait(_setting("CRAWL_SLOT_RETRY_SECONDS"), f"Waiting for a free crawl slot ({settings.FIRECRAWL_MAX_ACTIVE_JOBS} at a time).")
        job_id, log = service.start_crawl(start_url, limit=limit, depth=_setting("CRAWL_DEPTH"), webhook_url=webhook_url(), webhook_metadata={"task_id": task.pk})
        CrawlSnapshot.objects.create(venue=venue, start_url=start_url, remote_job_id=job_id, page_limit=limit, integration_request=log)
        task.remote_job_id, task.remote_started_at = job_id, timezone.now()
        task.status = Status.WAITING
        task.save(update_fields=["remote_job_id", "remote_started_at", "status"])
    return Wait(_setting("CRAWL_POLL_SECONDS"), f"Crawling {urlparse(start_url).netloc} (up to {limit} pages).")


def _release(task):
    task.remote_job_id = ""
    task.save(update_fields=["remote_job_id"])


def _check_crawl(task):
    service = FirecrawlService()
    snapshot = task.venue.crawls.filter(remote_job_id=task.remote_job_id).first()
    result = service.get_crawl(task.remote_job_id)
    if result["status"] not in {"completed", "failed", "cancelled"}:
        waited = (timezone.now() - task.remote_started_at).total_seconds() if task.remote_started_at else 0
        if waited > _setting("CRAWL_MAX_WAIT_SECONDS"):
            _close_snapshot(snapshot, CrawlSnapshot.Status.FAILED, error="Crawl did not finish in time.")
            _release(task)
            raise StopTask(f"Crawl did not finish within {_setting('CRAWL_MAX_WAIT_SECONDS')}s.")
        done = result.get("completed") or 0
        return Wait(_setting("CRAWL_POLL_SECONDS"), f"Crawling: {done} pages so far.")
    pages = result["pages"]
    errors = service.get_errors(task.remote_job_id)
    stored = store_pages(task.venue, snapshot, pages)
    page_count = len(stored)
    tally = CostTally()
    credits = result.get("credits_used")
    tally.add(FirecrawlService.estimated_cost(credits if credits is not None else page_count))
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    if snapshot:
        snapshot.credits_used = credits
        snapshot.failed_urls = [str(item.get("url", ""))[:500] for item in errors["errors"]][:100]
        snapshot.robots_blocked = [str(url)[:500] for url in errors["robotsBlocked"]][:100]
    if result["status"] != "completed" and not stored:
        _close_snapshot(snapshot, CrawlSnapshot.Status.FAILED, page_count=0, error=f"Firecrawl crawl ended {result['status']}.")
        _release(task)
        raise ProviderError(f"Firecrawl crawl ended {result['status']} with no pages.", provider="firecrawl", retryable=True)
    _close_snapshot(snapshot, CrawlSnapshot.Status.COMPLETED, page_count=page_count)
    collect_social_links(task.venue)
    if not stored:
        return Done(Status.SUCCEEDED, "Crawl finished but returned no pages.")
    _queue_menu(task)
    gaps = len(errors["errors"]) + len(errors["robotsBlocked"])
    note = f"; {gaps} pages could not be fetched" if gaps else ""
    return Done(Status.SUCCEEDED, f"Saved {page_count} pages{note}.")


def _close_snapshot(snapshot, status, *, page_count=None, error=""):
    if snapshot is None:
        return
    snapshot.status = status
    if page_count is not None:
        snapshot.page_count = page_count
    snapshot.error = error[:500]
    snapshot.finished_at = timezone.now()
    if status == CrawlSnapshot.Status.COMPLETED:
        snapshot.expires_at = snapshot.finished_at + timedelta(days=_setting("CRAWL_CACHE_DAYS"))
    snapshot.save()


PARKED_MARKERS = ("reconnect your domain", "this domain is parked", "buy this domain")


def store_pages(venue, snapshot, pages):
    """Save crawled pages immediately (Firecrawl keeps results for only 24 hours)."""
    stored = []
    now = timezone.now()
    for page in pages:
        if not isinstance(page, dict):
            continue
        metadata = page.get("metadata") or {}
        url = (metadata.get("sourceURL") or metadata.get("url") or page.get("url") or "")[:1000]
        markdown = page.get("markdown") or ""
        if not url or not markdown.strip():
            continue
        title = str(metadata.get("title") or "")[:500]
        if any(marker in f"{title} {markdown[:600]}".lower() for marker in PARKED_MARKERS):
            continue
        status_code = metadata.get("statusCode")
        if isinstance(status_code, int) and status_code >= 400:
            continue  # the site answered with an error page (e.g. 404); nothing to keep
        record, _ = WebPage.objects.update_or_create(
            venue=venue, url_hash=sha256(url),
            defaults={
                "snapshot": snapshot, "url": url, "content_hash": sha256(markdown), "title": title, "markdown": markdown,
                "status_code": status_code if isinstance(status_code, int) and 0 < status_code < 1000 else None,
                "kind": classify_page(url, title, markdown), "fetched_at": now,
                "links": [str(link)[:1000] for link in (page.get("links") or []) if isinstance(link, str)],
            },
        )
        stored.append(record)
    return stored
