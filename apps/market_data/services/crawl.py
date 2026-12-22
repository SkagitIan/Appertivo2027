"""Website crawl lane (Firecrawl).

At most FIRECRAWL_MAX_ACTIVE_JOBS crawls run at once across the whole system (plan limit: 5).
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

from apps.integrations.services.policies import require_provider_permission
from apps.integrations.services.firecrawl import FirecrawlService
from apps.integrations.services.provider_errors import ProviderError
from apps.market_data.models import AcquisitionTask, CrawlSnapshot, ExtractedMenu, WebPage
from apps.market_data.services.outcomes import CostTally, Done, StopTask, Wait
from apps.market_data.services import freecrawl
from apps.market_data.services.email_addresses import index_page_emails
from apps.market_data.services.pages import classify_page
from apps.market_data.services.social import collect_social_links

Kind = AcquisitionTask.Kind
Status = AcquisitionTask.Status
SLOT_LOCK_KEY = 7302
SITE_BLOCK_MARKERS = ("do not support this site", "site is not supported", "unsupported site")


class SiteBlockedError(ProviderError):
    """A provider refused one website; this must not block Firecrawl for other venues."""


def _site_specific_block(error):
    text = str(error).lower()
    return error.provider == "firecrawl" and error.status_code == 403 and any(marker in text for marker in SITE_BLOCK_MARKERS)


def _record_site_block(venue, reason):
    """Count only provider-confirmed site blocks, and stop after the configured threshold."""
    with transaction.atomic():
        current = type(venue).objects.select_for_update().get(pk=venue.pk)
        current.pricegap_site_failures += 1
        if current.pricegap_site_failures >= _setting("PRICE_CHECK_SITE_BLOCK_ATTEMPTS"):
            current.pricegap_site_blocked = True
        current.pricegap_site_block_reason = str(reason)[:300]
        current.save(update_fields=["pricegap_site_failures", "pricegap_site_blocked", "pricegap_site_block_reason", "updated_at"])
        return current.pricegap_site_failures, current.pricegap_site_blocked


def _clear_site_block(venue):
    if venue.pricegap_site_failures or venue.pricegap_site_block_reason:
        type(venue).objects.filter(pk=venue.pk, pricegap_site_blocked=False).update(
            pricegap_site_failures=0, pricegap_site_block_reason="", updated_at=timezone.now(),
        )


def _mark_pricegap_entry_blocked(task, venue):
    if task.run.competitor_set_id:
        from apps.market_data.models import CompetitorEntry

        task.run.competitor_set.entries.filter(venue=venue, match_status=CompetitorEntry.MatchStatus.MATCHED).update(
            match_status=CompetitorEntry.MatchStatus.WEBSITE_BLOCKED,
            match_note="Website blocked twice; excluded from PriceGap.",
        )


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
    if task.run.kind == task.run.Kind.PRICE and venue.pricegap_site_blocked:
        return Done(Status.SKIPPED, "Website skipped after two provider blocks; PriceGap will not include this venue.")
    require_provider_permission("website", "allow_store_content")
    if not (task.run.force_refresh or task.run.recrawl):
        snapshot = _fresh_snapshot(venue, start_url)
        if snapshot and task.run.kind == task.run.Kind.PRICE and venue.pk == task.run.subject_id:
            # Give the owner a fresh crawl after a scan with no usable prices.
            menu = ExtractedMenu.current_for(venue)
            if not menu or not menu.items.filter(price_min__gt=0).exists():
                snapshot = None
        if snapshot:
            if task.run.kind != task.run.Kind.PRICE:
                collect_social_links(venue)
            _queue_menu(task)
            return Done(Status.CACHED, f"Reused crawl from {snapshot.started_at:%b %d} ({snapshot.page_count} pages).")
    other = AcquisitionTask.objects.filter(kind=Kind.CRAWL, venue=venue).exclude(pk=task.pk).exclude(remote_job_id="").exclude(status__in=list(AcquisitionTask.TERMINAL)).exists()
    if other:
        return Wait(_setting("CRAWL_SLOT_RETRY_SECONDS"), "Another run is crawling this site; will reuse its pages.")
    free_note = ""
    if _setting("FREE_CRAWL"):
        done, free_note = _try_free_crawl(task, venue, start_url)
        if done:
            return done
    if task.run.recrawl and ExtractedMenu.current_for(venue, usable_only=True):  # a weekly re-check never pays for Firecrawl where a menu is already stored
        return Done(Status.SKIPPED, f"No menu pages from the free fetch{free_note}; the stored menu is kept (weekly checks do not use Firecrawl).")
    if task.run.kind == task.run.Kind.PREP:  # signup prep never spends Firecrawl credits
        return Done(Status.SKIPPED, f"No menu pages from the free fetch{free_note}; signup prep does not use Firecrawl.")
    if "firecrawl" in (task.run.blocked_providers or []):
        return Done(Status.SKIPPED, f"No menu pages from the free fetch{free_note}; Firecrawl is unavailable (account needs attention).")
    service = FirecrawlService()
    limit = _setting("CRAWL_PAGE_LIMIT")
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SLOT_LOCK_KEY])
            if active_crawl_count() >= settings.FIRECRAWL_MAX_ACTIVE_JOBS:
                return Wait(_setting("CRAWL_SLOT_RETRY_SECONDS"), f"Waiting for a free crawl slot ({settings.FIRECRAWL_MAX_ACTIVE_JOBS} at a time).")
            crawl_kwargs = {
                "limit": limit, "depth": _setting("CRAWL_DEPTH"), "webhook_url": webhook_url(),
                "webhook_metadata": {"task_id": task.pk},
            }
            if task.run.kind == task.run.Kind.PRICE:
                crawl_kwargs["include_links"] = False
            job_id, log = service.start_crawl(start_url, **crawl_kwargs)
            CrawlSnapshot.objects.create(venue=venue, start_url=start_url, remote_job_id=job_id, page_limit=limit, integration_request=log)
            task.remote_job_id, task.remote_started_at = job_id, timezone.now()
            task.status = Status.WAITING
            task.save(update_fields=["remote_job_id", "remote_started_at", "status"])
    except ProviderError as error:
        if task.run.kind == task.run.Kind.PRICE and _site_specific_block(error):
            failures, blocked = _record_site_block(venue, error)
            if blocked:
                _mark_pricegap_entry_blocked(task, venue)
            raise SiteBlockedError(
                f"PriceGap site block {failures}/{_setting('PRICE_CHECK_SITE_BLOCK_ATTEMPTS')}: {error}",
                provider="firecrawl", status_code=error.status_code,
            ) from error
        raise
    return Wait(_setting("CRAWL_POLL_SECONDS"), f"Crawling {urlparse(start_url).netloc} (up to {limit} pages).{free_note}")


def _try_free_crawl(task, venue, start_url):
    """Plain-HTTP fetch first (no cost). Returns (Done, note) when it found menu pages, else (None, why Firecrawl is needed)."""
    from apps.integrations.services.provider_errors import bounded_raw, finish_log, keep_until, start_log

    log = start_log("website", "free_crawl", {"url": start_url, "page_limit": _setting("FREE_CRAWL_PAGE_LIMIT")}, estimated_cost=0)
    try:
        result = freecrawl.crawl(start_url)
    except Exception as exc:  # the free path must never break the run: fall back to Firecrawl
        finish_log(log, "failed", error=f"{type(exc).__name__}: {exc}")
        return None, " (free fetch failed)"
    summary = {"fetched": result["fetched"], "accepted": result["accepted"], "reason": result["reason"]}
    finish_log(log, "succeeded" if result["accepted"] else "rejected", response_metadata=summary,
               raw=bounded_raw({"pages": [{"url": p["metadata"]["sourceURL"], "chars": len(p["markdown"]), "needs_javascript": p["metadata"].get("needs_javascript")} for p in result["pages"]]}))
    log.retention_expires_at = keep_until()
    log.save(update_fields=["retention_expires_at"])
    if not result["accepted"]:
        return None, f" (free fetch not enough: {result['reason']})"
    snapshot = CrawlSnapshot.objects.create(venue=venue, start_url=start_url, page_limit=_setting("FREE_CRAWL_PAGE_LIMIT"), integration_request=log)
    stored = store_pages(venue, snapshot, result["pages"], include_links=task.run.kind != task.run.Kind.PRICE)
    _close_snapshot(snapshot, CrawlSnapshot.Status.COMPLETED, page_count=len(stored))
    if task.run.kind != task.run.Kind.PRICE:
        collect_social_links(venue)
    if task.run.kind == task.run.Kind.PRICE:
        _clear_site_block(venue)
    if not stored:
        return None, " (free fetch kept no pages)"
    _queue_menu(task)
    return Done(Status.SUCCEEDED, f"Saved {len(stored)} pages (free fetch, no Firecrawl credits used)."), ""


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
    stored = store_pages(task.venue, snapshot, pages, include_links=task.run.kind != task.run.Kind.PRICE)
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
    if task.run.kind != task.run.Kind.PRICE:
        collect_social_links(task.venue)
    if task.run.kind == task.run.Kind.PRICE:
        _clear_site_block(task.venue)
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


def store_pages(venue, snapshot, pages, *, include_links=True):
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
        raw_links = page.get("links") or []
        links = []
        for link in raw_links:
            if isinstance(link, str):
                value = link
            elif isinstance(link, dict):
                value = link.get("url") or link.get("href") or ""
            else:
                value = ""
            if isinstance(value, str) and value:
                links.append(value[:1000])
        record, _ = WebPage.objects.update_or_create(
            venue=venue, url_hash=sha256(url),
            defaults={
                "snapshot": snapshot, "url": url, "content_hash": sha256(markdown), "title": title, "markdown": markdown,
                "status_code": status_code if isinstance(status_code, int) and 0 < status_code < 1000 else None,
                "kind": classify_page(url, title, markdown), "fetched_at": now,
                "links": links if include_links else [],
            },
        )
        # Email discovery is useful to outreach and costs nothing. It runs even
        # when links are omitted for a price-only crawl because page text still
        # contains many published addresses.
        index_page_emails(record, raw_links=raw_links)
        stored.append(record)
    return stored
