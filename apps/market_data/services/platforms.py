"""Yelp and Tripadvisor lanes (Outscraper): find the venue's listing, then save its newest reviews.

Finding the listing:
- Yelp: a yelp.com/biz link already in the venue's saved Google results, else an Outscraper Yelp search.
- Tripadvisor: a Restaurant_Review link already in the saved Google results, else one SerpAPI Google search
  limited to tripadvisor.com (Outscraper has no Tripadvisor search).
A listing that cannot be found is saved as not found, so the next run does not search again while it is fresh.
"""
import re
from datetime import timedelta
from difflib import SequenceMatcher
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.outscraper import fetch_platform_reviews, search_yelp
from apps.integrations.services.serpapi import SerpApiService
from apps.market_data.models import AcquisitionTask, PlatformListing, VenueReview
from apps.market_data.services.outcomes import CostTally, Done

Status = AcquisitionTask.Status
Platform = PlatformListing.Platform

YELP_BIZ = re.compile(r"^https?://(?:www\.|m\.)?yelp\.com/biz/[^/?#]+", re.IGNORECASE)
TRIPADVISOR_RESTAURANT = re.compile(r"^https?://(?:www\.)?tripadvisor\.[a-z.]+/Restaurant_Review-[^?#]+\.html", re.IGNORECASE)
NAME_MATCH = 0.6


def _setting(name):
    return settings.MARKET_DATA[name]


def _place(venue):
    return " ".join(part for part in (venue.city, venue.region) if part)


def _name_score(a, b):
    clean = lambda value: re.sub(r"[^a-z0-9]+", " ", (value or "").lower().replace("'", "")).strip()
    return SequenceMatcher(None, clean(a), clean(b)).ratio()


def _saved_link(venue, pattern):
    for result in venue.search_results.order_by("position"):
        match = pattern.match(result.link or "")
        if match:
            return match.group(0)
    return ""


def _fresh_listing(venue, platform):
    return PlatformListing.objects.filter(venue=venue, platform=platform, expires_at__gt=timezone.now()).first()


def _save_listing(venue, platform, *, status, url="", found_via="", business=None, note=""):
    business = business or {}
    now = timezone.now()
    listing, _ = PlatformListing.objects.update_or_create(
        venue=venue, platform=platform,
        defaults={
            "status": status, "url": url[:1000], "found_via": found_via, "note": note[:300],
            "listed_name": business.get("name", "")[:300], "rating": business.get("rating"), "review_count": business.get("review_count"),
            "ranking_text": business.get("ranking", "")[:300], "raw": business.get("raw", {}),
            "fetched_at": now, "expires_at": now + timedelta(days=_setting("PLATFORM_REFRESH_DAYS")),
        },
    )
    return listing


def _save_reviews(venue, platform, records):
    policy = require_provider_permission("outscraper", "allow_store_content")
    expires = timezone.now() + timedelta(days=policy.retention_days) if getattr(policy, "retention_days", None) else None
    created = 0
    for record in records:
        _, was_created = VenueReview.objects.update_or_create(
            venue=venue, provider=platform, external_id=record["review_id"],
            defaults={
                "rating": record["rating"], "text": record["text"], "published_at": record["published_at"],
                "source_url": record["source_url"], "owner_response": record["owner_response"], "raw": record["raw"],
                "content_expires_at": expires,
            },
        )
        created += was_created
    return created


def find_yelp_url(venue, tally):
    saved = _saved_link(venue, YELP_BIZ)
    if saved:
        return saved, "saved search result", ""
    query = "https://www.yelp.com/search?" + urlencode({"find_desc": venue.name, "find_loc": venue.address or _place(venue)})
    results, log = search_yelp(query, limit=_setting("PLATFORM_REVIEW_LIMIT"))
    tally.add_log(log)
    best = max(results, key=lambda item: _name_score(item["name"], venue.name), default=None)
    if best and YELP_BIZ.match(best["url"]) and _name_score(best["name"], venue.name) >= NAME_MATCH:
        return YELP_BIZ.match(best["url"]).group(0), "outscraper search", ""
    names = ", ".join(item["name"] for item in results[:3]) or "no results"
    return "", "outscraper search", f"No Yelp listing matched the name (closest: {names})."[:300]


def find_tripadvisor_url(venue, tally):
    saved = _saved_link(venue, TRIPADVISOR_RESTAURANT)
    if saved:
        return saved, "saved search result", ""
    require_provider_permission("serpapi", "allow_query")
    results, log = SerpApiService().search(f'site:tripadvisor.com "{venue.name}" {_place(venue)}'.strip(), engine="google")
    tally.add_log(log)
    for row in results:
        match = TRIPADVISOR_RESTAURANT.match(row["link"] or "")
        if match and _name_score(row["title"].split(",")[0].split(" - ")[0], venue.name) >= NAME_MATCH:
            return match.group(0), "serpapi search", ""
    return "", "serpapi search", "No Tripadvisor restaurant page found in Google results."


def _run_platform(task, platform, finder, sort=None):
    venue = task.venue
    listing = _fresh_listing(venue, platform)  # force_refresh does not re-fetch platform data while it is fresh
    if listing:
        label = "found" if listing.status == PlatformListing.Status.FOUND else "not found"
        return Done(Status.CACHED, f"Listing {label} on {listing.fetched_at:%b %d}; still fresh.")
    tally = CostTally()
    try:
        url, found_via, note = finder(venue, tally)
        if not url:
            _save_listing(venue, platform, status=PlatformListing.Status.NOT_FOUND, found_via=found_via, note=note)
            return Done(Status.SUCCEEDED, note)
        business, records, log = fetch_platform_reviews(platform, url, limit=_setting("PLATFORM_REVIEW_LIMIT"), sort=sort, timeout=_setting("REVIEWS_TIMEOUT"))
        tally.add_log(log)
    finally:
        tally.apply(task)
        task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    host = urlparse(url).netloc
    _save_listing(venue, platform, status=PlatformListing.Status.FOUND, url=url, found_via=found_via, business=business,
                  note="" if business else f"Reviews returned without business details ({host}).")
    created = _save_reviews(venue, platform, records)
    return Done(Status.SUCCEEDED, f"{len(records)} reviews ({created} new) from {host}.")


def run_yelp(task):
    return _run_platform(task, Platform.YELP, find_yelp_url, sort=_setting("YELP_REVIEW_SORT") or None)


def run_tripadvisor(task):
    return _run_platform(task, Platform.TRIPADVISOR, find_tripadvisor_url)
