"""Search-result lanes (SerpAPI). Raw results are stored; interpreting them is analysis work."""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.serpapi import SerpApiService
from apps.market_data.models import AcquisitionTask, SearchResult
from apps.market_data.services.outcomes import CostTally, Done
from apps.market_data.services.social import collect_social_links

Status = AcquisitionTask.Status


def venue_queries(venue, *, is_subject):
    """Subject: general + news. Competitor: general only. City in the query instead of a location parameter."""
    place = " ".join(part for part in (venue.city, venue.region) if part)
    base = f'"{venue.name}" {place}'.strip()
    queries = [("google", base)]
    if is_subject:
        queries.append(("google_news", base))
    return queries


def region_queries(region):
    place = " ".join(part for part in (region.city, region.region) if part)
    return [
        ("google_news", f"{place} restaurant news"),
        ("google", f"{place} events this month"),
        ("google", f"new restaurant opening {place}"),
    ]


def _store(queries, *, venue=None, region=None, cache_days):
    service = SerpApiService()
    tally = CostTally()
    now = timezone.now()
    expires = now + timedelta(days=cache_days)
    total = 0
    for engine, query in queries:
        results, log = service.search(query, engine=engine)
        tally.add_log(log)
        with transaction.atomic():
            SearchResult.objects.filter(venue=venue, region=region, query=query, engine=engine).delete()
            SearchResult.objects.bulk_create([
                SearchResult(venue=venue, region=region, query=query[:300], engine=engine, position=row["position"], title=row["title"],
                             link=row["link"], snippet=row["snippet"], source=row["source"], published_text=row["published_text"],
                             raw=row["raw"], fetched_at=now, expires_at=expires)
                for row in results
            ])
        total += len(results)
    return total, tally


def _queue_platforms(task):
    """Yelp and Tripadvisor start after the name search, whose results often already link to both listings."""
    from apps.market_data.services.runner import add_task

    add_task(task.run, AcquisitionTask.Kind.YELP, venue=task.venue, priority=task.priority + 5)
    add_task(task.run, AcquisitionTask.Kind.TRIPADVISOR, venue=task.venue, priority=task.priority + 6)


def run_venue_search(task):
    venue, run = task.venue, task.run
    if SearchResult.objects.filter(venue=venue, expires_at__gt=timezone.now()).exists():  # force_refresh re-crawls websites and re-extracts menus only; saved data here is reused while fresh
        collect_social_links(venue)
        _queue_platforms(task)
        return Done(Status.CACHED, "Search results still fresh.")
    require_provider_permission("serpapi", "allow_store_content")
    total, tally = _store(venue_queries(venue, is_subject=venue.pk == run.subject_id), venue=venue, cache_days=settings.MARKET_DATA["SEARCH_CACHE_DAYS"])
    collect_social_links(venue)
    _queue_platforms(task)
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    return Done(Status.SUCCEEDED, f"{total} results from {tally.calls} searches.")


def run_region_search(task):
    region, run = task.region, task.run
    fresh_after = timezone.now() - timedelta(days=settings.MARKET_DATA["REGION_CACHE_DAYS"])
    if region.last_fetched_at and region.last_fetched_at > fresh_after:
        return Done(Status.CACHED, f"Region results from {region.last_fetched_at:%b %d} still fresh.")
    require_provider_permission("serpapi", "allow_store_content")
    total, tally = _store(region_queries(region), region=region, cache_days=settings.MARKET_DATA["REGION_CACHE_DAYS"])
    tally.apply(task)
    task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    region.last_fetched_at = timezone.now()
    region.save(update_fields=["last_fetched_at"])
    return Done(Status.SUCCEEDED, f"{total} results from {tally.calls} searches.")
