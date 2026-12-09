"""Yelp and Tripadvisor lanes (Outscraper): find the venue's listing, then save its newest reviews.

Both steps are async Outscraper requests (submit, then poll), sharing the Outscraper slot limit.

- Search: an Outscraper Yelp search or Tripadvisor restaurant search, once per refresh (PLATFORM_REFRESH_DAYS). It is
  the only source of the listing's current rating and review count; review rows carry neither.
- Match: a result whose URL is the earlier listing or a link in the venue's saved Google results, else the best name
  match. Either way the listing must be in the venue's town (town in the URL or address); a same-named place
  elsewhere is rejected. If the search finds nothing, a saved or earlier URL in town is used without a rating.
- Reviews: the newest PLATFORM_REVIEW_LIMIT reviews of the matched URL.
A listing that cannot be found is saved as not found, so the next run does not search again while it is fresh.
The match is saved (already expired) before the reviews request, so a failed review fetch retries only the reviews.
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
    """(url, found_via, business, fetched_at) from an earlier found listing, even an expired one, or None."""
    listing = PlatformListing.objects.filter(venue=venue, platform=platform, status=PlatformListing.Status.FOUND).exclude(url="").first()
    if not listing:
        return None
    business = {"name": listing.listed_name, "rating": listing.rating, "review_count": listing.review_count, "ranking": listing.ranking_text, "raw": listing.raw}
    return listing.url, listing.found_via, business, listing.fetched_at


def _keep_url(venue, platform, url, found_via, business):
    """Save a matched listing as already expired: a retry reuses the match but still fetches its reviews."""
    listing = _save_listing(venue, platform, status=PlatformListing.Status.FOUND, url=url, found_via=found_via, business=business,
                            note="Listing found; reviews not fetched yet.")
    PlatformListing.objects.filter(pk=listing.pk).update(expires_at=timezone.now())


def _letters(value):
    return re.sub(r"[^a-z]", "", (value or "").lower())


def in_town(venue, url, address=""):
    """True when the venue's city appears in the listing URL slug or address (Mount_Vernon, mount-vernon, Mount Vernon)."""
    town = _letters(venue.city)
    return not town or town in _letters(url) or town in _letters(address)


def yelp_search_query(venue):
    return "https://www.yelp.com/search?" + urlencode({"find_desc": venue.name, "find_loc": venue.address or _place(venue)})


def tripadvisor_search_query(venue):
    return f"{venue.name} {_place(venue)}".strip()


def _tripadvisor_name(result, url):
    if result["name"]:
        return result["name"]
    slug = re.search(r"-Reviews-([^-]+)-", url)  # Restaurant_Review-g1-d2-Reviews-Cask_Cleaver-Mount_Vernon.html
    return slug.group(1).replace("_", " ") if slug else ""


def _candidates(results, pattern):
    """(url, name, result) for each result with a listing URL."""
    for result in results:
        links = [result["url"], *result.get("links", [])]
        url = next((pattern.match(link).group(0) for link in links if pattern.match(link or "")), "")
        if url:
            name = _tripadvisor_name(result, url) if pattern is TRIPADVISOR_RESTAURANT else result["name"]
            yield url, name, result


def pick_listing(venue, platform, results, expected_urls=()):
    """Return (url, note, business): an expected URL first, else the best name match; always in the venue's town."""
    pattern = LANES[platform]["link"]
    candidates = [(url, name, result) for url, name, result in _candidates(results, pattern) if in_town(venue, url, result.get("address", ""))]
    expected = {url.lower() for url in expected_urls if url}
    for url, name, result in candidates:
        if url.lower() in expected:
            return url, "", result
    scored = sorted(((_name_score(name, venue.name), url, result) for url, name, result in candidates), key=lambda item: item[0], reverse=True)
    if scored and scored[0][0] >= NAME_MATCH:
        return scored[0][1], "", scored[0][2]
    closest = ", ".join(f"{item['name']} ({item.get('address') or 'no address'})" for item in results[:3] if item["name"]) or "no results"
    return "", f"No {platform} listing in {venue.city or 'town'} matched the name (closest: {closest}).", None


def pick_yelp(venue, results, expected_urls=()):
    return pick_listing(venue, Platform.YELP, results, expected_urls)


def pick_tripadvisor(venue, results, expected_urls=()):
    return pick_listing(venue, Platform.TRIPADVISOR, results, expected_urls)


LANES = {  # lambdas so the module-level functions are looked up when called
    Platform.YELP: {"link": YELP_BIZ, "query": yelp_search_query, "send_search": lambda query, **kw: submit_yelp_search(query, **kw),
                    "parse": parse_yelp_search},
    Platform.TRIPADVISOR: {"link": TRIPADVISOR_RESTAURANT, "query": tripadvisor_search_query,
                           "send_search": lambda query, **kw: submit_tripadvisor_search(query, **kw), "parse": parse_tripadvisor_search},
}


def _expected_urls(venue, platform):
    known = _known_listing(venue, platform)
    saved = _saved_link(venue, LANES[platform]["link"])
    return [url for url in (known[0] if known else "", saved) if url and in_town(venue, url)]


def _submit_reviews(task, platform, url, sort):
    send = lambda: submit_platform_reviews(platform, url, limit=_setting("PLATFORM_REVIEW_LIMIT"), sort=sort)
    return outscraper_jobs.submit(task, send, stage="reviews", detail=f"Outscraper is collecting {platform} reviews.")


def _after_search(task, platform, payload, sort):
    venue, lane = task.venue, LANES[platform]
    expected = _expected_urls(venue, platform)
    url, note, business = pick_listing(venue, platform, lane["parse"](payload), expected)
    found_via = "outscraper search"
    if not url and expected:
        url, found_via, business = expected[0], "saved link (search found no match)", None
    if not url:
        _save_listing(venue, platform, status=PlatformListing.Status.NOT_FOUND, found_via="outscraper search", note=note)
        return Done(Status.SUCCEEDED, note)
    _keep_url(venue, platform, url, found_via, business)
    return _submit_reviews(task, platform, url, sort)


def _after_reviews(task, platform, payload):
    venue = task.venue
    business, records = parse_platform_reviews(payload, limit=_setting("PLATFORM_REVIEW_LIMIT"))
    url, found_via, known, _ = _known_listing(venue, platform) or ("", "", None, None)  # saved by _keep_url before the request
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
    if known and known[3] > timezone.now() - timedelta(days=_setting("PLATFORM_REFRESH_DAYS")):
        return _submit_reviews(task, platform, known[0], sort)  # matched recently; only the reviews are missing
    lane = LANES[platform]
    query = lane["query"](venue)
    send = lambda: lane["send_search"](query, limit=_setting("PLATFORM_REVIEW_LIMIT"))
    return outscraper_jobs.submit(task, send, stage="search", detail=f"Outscraper is searching {platform}.")


def run_yelp(task):
    return _run_platform(task, Platform.YELP, sort=_setting("YELP_REVIEW_SORT") or None)


def run_tripadvisor(task):
    return _run_platform(task, Platform.TRIPADVISOR)
