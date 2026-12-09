"""Yelp and Tripadvisor lanes (Outscraper): find the venue's listing, then save its newest reviews.

Finding the listing:
- Yelp: a yelp.com/biz link already in the venue's saved Google results, else an Outscraper Yelp search.
- Tripadvisor: a Restaurant_Review link already in the saved Google results, else an Outscraper Tripadvisor
  restaurant search.
- Either: the URL of an earlier listing for this venue, even an expired one, so a re-run never searches again.
A listing that cannot be found is saved as not found, so the next run does not search again while it is fresh.
If the review fetch fails after the listing was found, the URL is kept (already expired) so the next run only
retries the reviews.
Outscraper's review rows carry no business rating or count; those come from the search result when there was one.
"""
import re
from datetime import timedelta
from difflib import SequenceMatcher
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.outscraper import fetch_platform_reviews, search_tripadvisor, search_yelp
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


def _known_listing(venue, platform):
    """(url, found_via, business) from an earlier found listing, even an expired one, or None."""
    listing = PlatformListing.objects.filter(venue=venue, platform=platform, status=PlatformListing.Status.FOUND).exclude(url="").first()
    if not listing:
        return None
    business = {"name": listing.listed_name, "rating": listing.rating, "review_count": listing.review_count, "ranking": listing.ranking_text, "raw": listing.raw}
    return listing.url, listing.found_via, business


def find_yelp_url(venue, tally):
    """Return (url, found_via, note, business from the search or None)."""
    saved = _saved_link(venue, YELP_BIZ)
    if saved:
        return saved, "saved search result", "", None
    query = "https://www.yelp.com/search?" + urlencode({"find_desc": venue.name, "find_loc": venue.address or _place(venue)})
    results, log = search_yelp(query, limit=_setting("PLATFORM_REVIEW_LIMIT"))
    tally.add_log(log)
    best = max(results, key=lambda item: _name_score(item["name"], venue.name), default=None)
    if best and YELP_BIZ.match(best["url"]) and _name_score(best["name"], venue.name) >= NAME_MATCH:
        return YELP_BIZ.match(best["url"]).group(0), "outscraper search", "", best
    names = ", ".join(item["name"] for item in results[:3]) or "no results"
    return "", "outscraper search", f"No Yelp listing matched the name (closest: {names}).", None


def _tripadvisor_name(result, url):
    if result["name"]:
        return result["name"]
    slug = re.search(r"-Reviews-([^-]+)-", url)  # Restaurant_Review-g1-d2-Reviews-Cask_Cleaver-Mount_Vernon.html
    return slug.group(1).replace("_", " ") if slug else ""


def find_tripadvisor_url(venue, tally):
    """Return (url, found_via, note, business from the search or None)."""
    saved = _saved_link(venue, TRIPADVISOR_RESTAURANT)
    if saved:
        return saved, "saved search result", "", None
    results, log = search_tripadvisor(f"{venue.name} {_place(venue)}".strip(), limit=_setting("PLATFORM_REVIEW_LIMIT"))
    tally.add_log(log)
    for result in results:
        url = next((TRIPADVISOR_RESTAURANT.match(link).group(0) for link in [result["url"], *result["links"]] if TRIPADVISOR_RESTAURANT.match(link or "")), "")
        if url and _name_score(_tripadvisor_name(result, url), venue.name) >= NAME_MATCH:
            return url, "outscraper search", "", result
    names = ", ".join(item["name"] for item in results[:3] if item["name"]) or "no restaurant results"
    return "", "outscraper search", f"No Tripadvisor restaurant matched the name (closest: {names}).", None


def _run_platform(task, platform, finder, sort=None):
    venue = task.venue
    listing = _fresh_listing(venue, platform)  # force_refresh does not re-fetch platform data while it is fresh
    if listing:
        label = "found" if listing.status == PlatformListing.Status.FOUND else "not found"
        return Done(Status.CACHED, f"Listing {label} on {listing.fetched_at:%b %d}; still fresh.")
    tally = CostTally()
    try:
        known = _known_listing(venue, platform)
        url, found_via, note, searched = (known[0], known[1], "", known[2]) if known else finder(venue, tally)
        if not url:
            _save_listing(venue, platform, status=PlatformListing.Status.NOT_FOUND, found_via=found_via, note=note[:300])
            return Done(Status.SUCCEEDED, note)
        try:
            business, records, log = fetch_platform_reviews(platform, url, limit=_setting("PLATFORM_REVIEW_LIMIT"), sort=sort, timeout=_setting("REVIEWS_TIMEOUT"))
        except Exception as exc:
            kept = _save_listing(venue, platform, status=PlatformListing.Status.FOUND, url=url, found_via=found_via, business=searched,
                                 note=f"Reviews not fetched yet: {exc}")
            PlatformListing.objects.filter(pk=kept.pk).update(expires_at=timezone.now())  # retry the reviews next run, skip the search
            raise
        tally.add_log(log)
    finally:
        tally.apply(task)
        task.save(update_fields=["estimated_cost_usd", "cost_unknown"])
    details = business or searched
    _save_listing(venue, platform, status=PlatformListing.Status.FOUND, url=url, found_via=found_via, business=details,
                  note="" if details else "No rating or review count returned.")
    created = _save_reviews(venue, platform, records)
    return Done(Status.SUCCEEDED, f"{len(records)} reviews ({created} new) from {urlparse(url).netloc}.")


def run_yelp(task):
    return _run_platform(task, Platform.YELP, find_yelp_url, sort=_setting("YELP_REVIEW_SORT") or None)


def run_tripadvisor(task):
    return _run_platform(task, Platform.TRIPADVISOR, find_tripadvisor_url)
