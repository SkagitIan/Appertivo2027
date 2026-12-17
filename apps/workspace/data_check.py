"""Data check: what Appertivo can see about a restaurant, and what the owner could add to make every tool better.

One list of facts (website, menu, reviews, local research, competitors, ...) computed from stored data only (no provider calls),
shown on the overview and, filtered to what each tool needs, on every tool tile. Each item is good, thin, missing, pending or soon,
and says what to do about it when the owner can do something.
"""
from datetime import timedelta
from urllib.parse import urlparse

from django.urls import reverse
from django.utils import timezone

from apps.market_data.models import RegionalProfile, VenueReview
from apps.market_data.services.menu_upload import limit as upload_limit

from . import review_topup
from .menu_source import restaurant_menu

REVIEW_WINDOW_DAYS = 90
GOOD_REVIEWS = 30  # same bar the report chain uses (MIN_SUBJECT_REVIEWS)

# What each tool reads. Keys are item keys below; tool keys are tool_catalog keys.
TOOL_NEEDS = {
    "delivery": ["menu", "reviews", "competitors", "region"],
    "specials": ["menu", "region", "trends"],
    "competitive": ["google", "website", "menu", "reviews"],
    "pricecheck": ["google", "website", "menu"],
    "neighborhood": ["google", "menu", "competitors"],
    "opportunities": ["google", "menu", "competitors", "region"],
}


def _item(key, label, state, detail, cta="", url="", action=""):
    """`action` names a POST the owner can start from the row (for example fetching more reviews); `url` is a plain link."""
    return {"key": key, "label": label, "state": state, "ok": state == "good", "detail": detail, "cta": cta, "url": url, "action": action}


def recent_review_count(venue):
    since = timezone.now() - timedelta(days=REVIEW_WINDOW_DAYS)
    return VenueReview.objects.filter(venue=venue, published_at__gte=since).exclude(text="").count()


def _menu_upload_url(next_url=""):
    return reverse("app-menu") + (f"?next={next_url}" if next_url else "")


def checks(restaurant):
    """All items, as {key: item}. Database reads only."""
    venue = restaurant.venue if restaurant.venue_id else None
    items = {}

    rating = (venue.places_normalized or {}).get("rating") if venue else None
    items["google"] = (_item("google", "Google listing", "good", f"Found{f', {rating} stars' if rating else ''}") if venue
                       else _item("google", "Google listing", "missing", "Not linked yet", "Find your restaurant", reverse("onboarding")))

    site = (venue.website if venue and venue.website else "") or restaurant.website
    host = (urlparse(site).netloc or site).removeprefix("www.") if site else ""
    items["website"] = (_item("website", "Website", "good", host) if site
                        else _item("website", "Website", "missing", "We couldn't find one", "Add your website", reverse("app-restaurant")))

    menu = restaurant_menu(restaurant)
    count = len(menu["items"])
    where = "your upload" if menu["source"] == "owner" else "your website"
    if count >= upload_limit("MIN_ITEMS"):
        items["menu"] = _item("menu", "Menu", "good", f"{count} dishes from {where}", "Replace", _menu_upload_url())
    elif count:
        items["menu"] = _item("menu", "Menu", "thin", f"Only {count} dishes found", "Upload your full menu", _menu_upload_url())
    else:
        items["menu"] = _item("menu", "Menu", "missing", "None found", "Upload your menu", _menu_upload_url())

    reviews = recent_review_count(venue) if venue else 0
    if venue and review_topup.in_progress(venue):
        items["reviews"] = _item("reviews", "Reviews", "working", f"Fetching more ({reviews} so far). This takes a few minutes")
    elif reviews >= GOOD_REVIEWS:
        items["reviews"] = _item("reviews", "Reviews", "good", f"{reviews} with text in the last {REVIEW_WINDOW_DAYS} days")
    else:
        detail = f"{reviews} in the last {REVIEW_WINDOW_DAYS} days (we like {GOOD_REVIEWS}+)" if reviews else f"None stored for the last {REVIEW_WINDOW_DAYS} days"
        items["reviews"] = _item("reviews", "Reviews", "thin" if reviews else "missing", detail, "Get more reviews" if venue else "",
                                 action="reviews_more" if venue else "")

    region_ready = False
    if venue:
        from apps.market_data.services.venues import region_for

        region = region_for(venue)
        region_ready = bool(region and RegionalProfile.objects.filter(region=region).exists())
    items["region"] = (_item("region", "Local research", "good", f"What {restaurant.city or 'your area'} eats and grows") if region_ready
                       else _item("region", "Local research", "pending", "We're researching your area", "", ""))

    competitors = 0
    if venue:
        from apps.review_analysis.services.runner import competitors_for_restaurant

        competitors = len(competitors_for_restaurant(restaurant))
    items["competitors"] = (_item("competitors", "Nearby restaurants", "good", f"{competitors} compared") if competitors
                            else _item("competitors", "Nearby restaurants", "missing", "Not compared yet", "Run analysis", reverse("app-competitive")))

    from apps.market_data.services import trends

    fresh = trends.current()
    items["trends"] = (_item("trends", "National food trends", "good", f"Brief from {fresh.period}") if fresh
                       else _item("trends", "National food trends", "pending", "Our monthly brief is being prepared"))
    items["invoices"] = _item("invoices", "Invoices & costs", "soon", "Coming later: supplier invoices for real food costs")
    return items


def summary(items):
    """One line for the overview: good to go, or the first thing the owner can fix."""
    order = [k for k in ("menu", "website", "google", "reviews", "competitors") if k in items]
    todo = next((items[k] for k in order if items[k]["state"] in ("missing", "thin") and (items[k]["url"] or items[k]["action"])), None)
    return {"good": todo is None, "todo": todo,
            "message": "Good to go. Your tools have what they need." if todo is None else f"{todo['label']}: {todo['detail'].lower()}."}


def for_tool(items, tool_key):
    """The items one tool reads, in its own order, plus whether anything it needs is still open."""
    rows = [items[k] for k in TOOL_NEEDS.get(tool_key, []) if k in items]
    needs = next((r for r in rows if r["state"] in ("missing", "thin") and (r["url"] or r["action"])), None)
    return {"rows": rows, "ready": needs is None, "todo": needs}
