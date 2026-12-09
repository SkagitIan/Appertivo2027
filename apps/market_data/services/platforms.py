"""Yelp and Tripadvisor lanes (Outscraper): find the venue's listing, then save its newest reviews.

Both steps are async Outscraper requests (submit, then poll), sharing the Outscraper slot limit.

Finding the listing, cheapest first:
- the URL of an earlier listing for this venue, even an expired one, so a re-run never searches again;
- a yelp.com/biz or Restaurant_Review link already in the venue's saved Google results;
- an Outscraper Yelp search or Tripadvisor restaurant search.
A listing that cannot be found is saved as not found, so the next run does not search again while it is fresh.
Once found, the URL is saved (already expired) before the reviews request, so a failed review fetch only retries the
reviews. Outscraper's review rows carry no business rating or count; those come from the search row when there was one.
"""
import re
from datetime import timedelta
from difflib import SequenceMatcher
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.services.outscraper import (
    parse_platform_reviews, parse_tripadvisor_search, parse_yelp_search, submit_platform_reviews, submit_tripadvisor_search,
    submit_yelp_search,
)
from apps.market_data.services import outscraper_jobs
from apps.market_data.models import AcquisitionTask, PlatformListing, VenueReview
from apps.market_data.services.outcomes import Done, Wait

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


def _keep_url(venue, platform, url, found_via, business):
    """Save a found listing as already expired: later runs reuse the URL but still fetch its reviews."""
    listing = _save_listing(venue, platform, status=PlatformListing.Status.FOUND, url=url, found_via=found_via, business=business,
                            note="Listing found; reviews not fetched yet.")
    PlatformListing.objects.filter(pk=listing.pk).update(expires_at=timezone.now())


def yelp_search_query(venue):
    return "https://www.yelp.com/search?" + urlencode({"find_desc": venue.name, "find_loc": venue.address or _place(venue)})


def tripadvisor_search_query(venue):
    return f"{venue.name} {_place(venue)}".strip()


def pick_yelp(venue, results):
    """Return (url, note, business) for the search result whose name matches the venue."""
    best = max(results, key=lambda item: _name_score(item["name"], venue.name), default=None)
    if best and YELP_BIZ.match(best["url"]) and _name_score(best["name"], venue.name) >= NAME_MATCH:
        return YELP_BIZ.match(best["url"]).group(0), "", best
    names = ", ".join(item["name"] for item in results[:3]) or "no results"
    return "", f"No Yelp listing matched the name (closest: {names}).", None


def _tripadvisor_name(result, url):
    if result["name"]:
        return result["name"]
    slug = re.search(r"-Reviews-([^-]+)-", url)  # Restaurant_Review-g1-d2-Reviews-Cask_Cleaver-Mount_Vernon.html
    return slug.group(1).replace("_", " ") if slug else ""


def pick_tripadvisor(venue, results):
    """Return (url, note, business) for the first Restaurant_Review link whose name matches the venue."""
    for result in results:
        url = next((TRIPADVISOR_RESTAURANT.match(link).group(0) for link in [result["url"], *result["links"]] if TRIPADVISOR_RESTAURANT.match(link or "")), "")
        if url and _name_score(_tripadvisor_name(result, url), venue.name) >= NAME_MATCH:
            return url, "", result
    names = ", ".join(item["name"] for item in results[:3] if item["name"]) or "no restaurant results"
    return "", f"No Tripadvisor restaurant matched the name (closest: {names}).", None


LANES = {  # lambdas so the module-level functions are looked up when called
    Platform.YELP: {"link": YELP_BIZ, "query": yelp_search_query, "send_search": lambda query, **kw: submit_yelp_search(query, **kw),
                    "parse": parse_yelp_search, "pick": pick_yelp},
    Platform.TRIPADVISOR: {"link": TRIPADVISOR_RESTAURANT, "query": tripadvisor_search_query,
                           "send_search": lambda query, **kw: submit_tripadvisor_search(query, **kw), "parse": parse_tripadvisor_search, "pick": pick_tripadvisor},
}


def _submit_reviews(task, platform, url, sort):
    send = lambda: submit_platform_reviews(platform, url, limit=_setting("PLATFORM_REVIEW_LIMIT"), sort=sort)
    return outscraper_jobs.submit(task, send, stage="reviews", detail=f"Outscraper is collecting {platform} reviews.")


def _after_search(task, platform, payload, sort):
    venue, lane = task.venue, LANES[platform]
    url, note, business = lane["pick"](venue, lane["parse"](payload))
    if not url:
        _save_listing(venue, platform, status=PlatformListing.Status.NOT_FOUND, found_via="outscraper search", note=note)
        return Done(Status.SUCCEEDED, note)
    _keep_url(venue, platform, url, "outscraper search", business)
    return _submit_reviews(task, platform, url, sort)


def _after_reviews(task, platform, payload):
    venue = task.venue
    business, records = parse_platform_reviews(payload, limit=_setting("PLATFORM_REVIEW_LIMIT"))
    url, found_via, known = _known_listing(venue, platform) or ("", "", None)  # saved by _keep_url before the request
    details = business or known
    has_numbers = bool(details and (details.get("rating") is not None or details.get("review_count") is not None))
    _save_listing(venue, platform, status=PlatformListing.Status.FOUND, url=url, found_via=found_via, business=details,
                  note="" if has_numbers else "No rating or review count returned.")
    created = _save_reviews(venue, platform, records)
    return Done(Status.SUCCEEDED, f"{len(records)} reviews ({created} new) from {urlparse(url).netloc}.")


def _run_platform(task, platform, sort=None):
    venue = task.venue
    if task.remote_job_id:
        stage, payload = outscraper_jobs.poll(task)
        if payload is None:
            return Wait(_setting("OUTSCRAPER_POLL_SECONDS"), f"Outscraper is working on the {platform} {stage}.")
        outscraper_jobs.release(task)
        return _after_search(task, platform, payload, sort) if stage == "search" else _after_reviews(task, platform, payload)
    listing = _fresh_listing(venue, platform)  # force_refresh does not re-fetch platform data while it is fresh
    if listing:
        label = "found" if listing.status == PlatformListing.Status.FOUND else "not found"
        return Done(Status.CACHED, f"Listing {label} on {listing.fetched_at:%b %d}; still fresh.")
    known = _known_listing(venue, platform)
    if known:
        return _submit_reviews(task, platform, known[0], sort)
    lane = LANES[platform]
    saved = _saved_link(venue, lane["link"])
    if saved:
        _keep_url(venue, platform, saved, "saved search result", None)
        return _submit_reviews(task, platform, saved, sort)
    query = lane["query"](venue)
    send = lambda: lane["send_search"](query, limit=_setting("PLATFORM_REVIEW_LIMIT"))
    return outscraper_jobs.submit(task, send, stage="search", detail=f"Outscraper is searching {platform}.")


def run_yelp(task):
    return _run_platform(task, Platform.YELP, sort=_setting("YELP_REVIEW_SORT") or None)


def run_tripadvisor(task):
    return _run_platform(task, Platform.TRIPADVISOR)
