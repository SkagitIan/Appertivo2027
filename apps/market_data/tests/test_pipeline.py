"""End-to-end and unit tests for the market data acquisition pipeline. Every provider is mocked."""
import hashlib
import hmac
import json
from contextlib import ExitStack
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Organization
from apps.ai_engine.models import AIRequest
from apps.integrations.services.provider_errors import ProviderError, finish_log, start_log
from apps.market_data.models import (
    AcquisitionRun, AcquisitionTask, CompetitorEntry, CrawlSnapshot, ExtractedMenu, MenuAsset, MenuItem,
    RegionalProfile, SearchResult, Venue, VenueReview, WebPage,
)
from apps.market_data.services import crawl as crawl_service
from apps.market_data.services import dispatch
from apps.market_data.services.runner import execute_task, start_run
from apps.restaurants.models import ExternalBusinessIdentity, PlaceSnapshot, Restaurant

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SUBJECT_ID = "place-subject"
INLINE = {**settings.MARKET_DATA, "DISPATCH": "inline", "MAX_COMPETITORS": 12, "OPENAI_POLL_SECONDS": 1, "CRAWL_POLL_SECONDS": 1}

DISCOVERY_PAYLOAD = {
    "search_summary": "Searched Mount Vernon dining.",
    "candidates": [
        {"name": "Rival Grill", "address": "2 Main St, Mount Vernon, WA", "website_url": None, "occasion": "direct", "reason": "Same burgers, same street.", "source_urls": ["https://example.com/a"]},
        {"name": "Sample Kitchen", "address": "1 Main St", "website_url": None, "occasion": "direct", "reason": "Is the subject.", "source_urls": []},
        {"name": "Old Diner", "address": "5 Elm St, Mount Vernon, WA", "website_url": None, "occasion": "family_casual", "reason": "Family meals.", "source_urls": []},
        {"name": "Far Away Bistro", "address": "9 Distant Rd, Spokane, WA", "website_url": None, "occasion": "date_night", "reason": "Date night.", "source_urls": []},
        {"name": "Ghost Place", "address": "Nowhere", "website_url": None, "occasion": "local_draw", "reason": "Unverifiable.", "source_urls": []},
        {"name": "Second Rival", "address": "8 Oak St, Mount Vernon, WA", "website_url": "https://second.example/", "occasion": "drinks_social", "reason": "Happy hour.", "source_urls": []},
    ],
}

PLACES = {
    "Rival Grill": [{"id": "place-rival", "displayName": {"text": "Rival Grill"}, "formattedAddress": "2 Main St, Mount Vernon, WA 98273, USA", "location": {"latitude": 48.4210, "longitude": -122.3340}, "businessStatus": "OPERATIONAL", "websiteUri": "https://rival.example/"}],
    "Old Diner": [{"id": "place-old", "displayName": {"text": "Old Diner"}, "formattedAddress": "5 Elm St, Mount Vernon, WA 98273, USA", "location": {"latitude": 48.42, "longitude": -122.33}, "businessStatus": "CLOSED_PERMANENTLY"}],
    "Far Away Bistro": [{"id": "place-far", "displayName": {"text": "Far Away Bistro"}, "formattedAddress": "9 Distant Rd, Spokane, WA 99201, USA", "location": {"latitude": 47.6588, "longitude": -117.4260}, "businessStatus": "OPERATIONAL"}],
    "Ghost Place": [{"id": "place-x", "displayName": {"text": "Completely Different Tavern"}, "formattedAddress": "77 Other Ave", "location": {"latitude": 48.42, "longitude": -122.33}, "businessStatus": "OPERATIONAL"}],
    "Second Rival": [{"id": "place-second", "displayName": {"text": "Second Rival"}, "formattedAddress": "8 Oak St, Mount Vernon, WA 98273, USA", "location": {"latitude": 48.43, "longitude": -122.34}, "businessStatus": "OPERATIONAL"}],
}


def _log(provider, operation, cost=None):
    log = start_log(provider, operation, {}, estimated_cost=cost)
    return finish_log(log, "succeeded")


class FakeDiscoveryGateway:
    collect_calls = 0
    submit_error = None

    def submit_background(self, prompt, **kwargs):
        if FakeDiscoveryGateway.submit_error:
            raise FakeDiscoveryGateway.submit_error
        assert kwargs["tools"][0]["type"] == "web_search"
        AIRequest.objects.create(request_id="req-discovery", provider="openai", model="test-model", task_category="structured")
        return {"request_id": "req-discovery", "response_id": "resp-1", "status": "queued"}

    def collect_background(self, request_id, response_id, response_schema=None):
        FakeDiscoveryGateway.collect_calls += 1
        if FakeDiscoveryGateway.collect_calls == 1:
            return None  # still running on the first check
        AIRequest.objects.filter(request_id=request_id).update(status="succeeded", estimated_cost_usd=Decimal("0.05"))
        return {"request_id": request_id, "provider": "openai", "model": "test-model", "structured_output": DISCOVERY_PAYLOAD}


def fake_search_text_near(query, **kwargs):
    name = query.split(",")[0]
    return PLACES.get(name, []), _log("google_places", "text_search")


def fake_place_details(place_id, **kwargs):
    names = {place["id"]: place["displayName"]["text"] for places in PLACES.values() for place in places}
    normalized = {"display_name": names.get(place_id, "Sample Kitchen"), "formatted_address": "Somewhere", "city": "Mount Vernon", "region": "WA",
                  "latitude": 48.42, "longitude": -122.33, "website_uri": f"https://{place_id}.example/", "business_status": "OPERATIONAL", "address_components": []}
    return normalized, {}, ["id"], _log("google_places", "place_details", Decimal("0.017"))


class FakeOutscraper:
    """Async Outscraper: submit returns a request ID; the first result read is still pending, the next is ready.

    Payloads follow the examples in Outscraper's API docs, so the real parsers run.
    """
    requests = {}
    polled = set()
    max_in_flight = 0

    @classmethod
    def reset(cls):
        cls.requests, cls.polled, cls.max_in_flight = {}, set(), 0

    @classmethod
    def add(cls, kind, value):
        in_flight = AcquisitionTask.objects.exclude(remote_job_id="").exclude(status__in=list(AcquisitionTask.TERMINAL)).filter(
            kind="reviews").count()
        cls.max_in_flight = max(cls.max_in_flight, in_flight)
        request_id = f"req-{len(cls.requests) + 1}"
        cls.requests[request_id] = (kind, value)
        return request_id, _log("outscraper", kind)

    @classmethod
    def result(cls, request_id):
        if request_id not in cls.polled:
            cls.polled.add(request_id)
            return None
        kind, value = cls.requests[request_id]
        if kind == "reviews":
            rows = [{"reviews_data": [{"review_id": f"{value}-r1", "review_rating": 5, "review_text": "Great burger", "review_timestamp": int(timezone.now().timestamp())}]}]
        return {"id": request_id, "status": "Success", "data": rows}


def fake_reviews(place_id, **kwargs):
    return FakeOutscraper.add("reviews", place_id)


class FakeFirecrawl:
    started = []
    status_calls = {}
    max_concurrent_seen = 0

    def __init__(self, *args, **kwargs):
        pass

    def start_crawl(self, url, *, limit, depth, webhook_url=None, webhook_metadata=None):
        assert limit == settings.MARKET_DATA["CRAWL_PAGE_LIMIT"]
        FakeFirecrawl.started.append(url)
        FakeFirecrawl.max_concurrent_seen = max(FakeFirecrawl.max_concurrent_seen, crawl_service.active_crawl_count() + 1)
        return f"job-{len(FakeFirecrawl.started)}", _log("firecrawl", "crawl_start")

    def get_crawl(self, job_id):
        calls = FakeFirecrawl.status_calls[job_id] = FakeFirecrawl.status_calls.get(job_id, 0) + 1
        if calls == 1:
            return {"status": "scraping", "completed": 1, "pages": []}
        base = "https://" + job_id + ".example"
        return {"status": "completed", "credits_used": 2, "pages": [
            {"markdown": "Welcome to our restaurant. About our story.", "metadata": {"sourceURL": base + "/", "title": "Home", "statusCode": 200}},
            {"markdown": "## Dinner Menu\nEntrees\nSmash Burger $16\nFish Tacos $18\nDesserts\nPie $8\n![Dinner menu](https://img.example/menu.png)", "metadata": {"sourceURL": base + "/menu", "title": "Menu", "statusCode": 200}},
            {"markdown": "Not found", "metadata": {"sourceURL": base + "/gone", "title": "404", "statusCode": 404}},
        ]}

    def get_errors(self, job_id):
        return {"errors": [], "robotsBlocked": []}

    @staticmethod
    def estimated_cost(pages):
        return None


class FakeMenuGateway:
    image_error = None

    tag_error = None
    tag_calls = []

    def generate(self, prompt, **kwargs):
        if kwargs.get("task_category") == "low_cost":  # dish tagging on the cheap model
            FakeMenuGateway.tag_calls.append(prompt)
            if FakeMenuGateway.tag_error:
                raise FakeMenuGateway.tag_error
            request_id = f"tag-{AIRequest.objects.count()}"
            AIRequest.objects.create(request_id=request_id, provider="gemini", model="cheap-model", status="succeeded", estimated_cost_usd=Decimal("0.001"))
            index = next(line.split(".")[0] for line in prompt.splitlines() if "Smash Burger" in line)
            rows = [{"index": int(index), "tags": ["comfort_food", "not_a_tag"]}]
            return {"request_id": request_id, "provider": "gemini", "model": "cheap-model", "structured_output": {"items": rows}}
        request_id = f"menu-{AIRequest.objects.count()}"
        AIRequest.objects.create(request_id=request_id, provider="openai", model="test-model", status="succeeded", estimated_cost_usd=Decimal("0.01"))
        if kwargs.get("images"):
            if FakeMenuGateway.image_error:
                raise FakeMenuGateway.image_error
            items = [{"name": "Chalkboard Special", "category": "Specials", "description": None, "price_text": "$21", "price_min": 21, "price_max": 21,
                      "variants": [], "included_items": [], "ingredients_explicit": [], "ingredients_inferred": ["beef"], "source_url": "https://img.example/menu.png", "evidence_excerpt": "Special $21"}]
            return {"request_id": request_id, "provider": "openai", "model": "test-model", "structured_output": {"status": "complete", "items": items, "coverage_notes": []}}
        items = [
            {"name": "Smash Burger", "category": "Entrees", "description": "With fries", "price_text": "$16", "price_min": 16, "price_max": 16, "variants": [], "included_items": ["fries"],
             "ingredients_explicit": [], "ingredients_inferred": ["beef", "bun"], "source_url": "https://x/menu", "evidence_excerpt": "Smash Burger $16"},
            {"name": "Smash Burger", "category": "Entrees", "description": "dup", "price_text": "$16", "price_min": 16, "price_max": 16, "variants": [], "included_items": [],
             "ingredients_explicit": [], "ingredients_inferred": [], "source_url": "https://x/menu", "evidence_excerpt": "dup"},
            {"name": "Pie", "category": "Desserts", "description": None, "price_text": None, "price_min": None, "price_max": None, "variants": [], "included_items": [],
             "ingredients_explicit": [], "ingredients_inferred": [], "source_url": "https://x/menu", "evidence_excerpt": "Pie"},
        ]
        return {"request_id": request_id, "provider": "openai", "model": "test-model", "structured_output": {"status": "complete", "items": items, "coverage_notes": []}}


class FakeSerp:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    def search(self, query, *, engine="google", location=None, num=10):
        FakeSerp.calls.append((engine, query))
        rows = [{"position": 1, "title": f"Result for {query}", "link": "https://news.example/1", "snippet": "Snippet", "source": "News", "published_text": "2 days ago", "raw": {}}]
        return rows, _log("serpapi", f"search_{engine}")


REGION_PAYLOAD = {
    "area_summary": "Farm country dining with a strong seafood thread.",
    "trade_area": ["Mount Vernon", "Burlington", "La Conner"],
    "findings": [
        {"section": "local_ingredient", "title": "Samish Bay oysters", "detail": "Local menus feature them.", "dishes": ["Oysters"], "venues": [],
         "months": [], "evidence_date": "2026-05-01", "source_urls": ["https://news.example/oysters"], "basis": "sourced"},
        {"section": "unmet_demand", "title": "No late-night food", "detail": "Forum posts ask for it.", "dishes": [], "venues": [],
         "months": [], "evidence_date": None, "source_urls": ["https://forum.example/a", "https://forum.example/b"], "basis": "sourced"},
        {"section": "seasonal", "title": "Tulip festival", "detail": "April crowds.", "dishes": [], "venues": [], "months": [4, 13],
         "evidence_date": None, "source_urls": [], "basis": "sourced"},
        {"section": "local_interest", "title": "Dropped", "detail": "", "dishes": [], "venues": [], "months": [], "evidence_date": None, "source_urls": [], "basis": "sourced"},
        {"section": "not_a_section", "title": "Dropped", "detail": "", "dishes": [], "venues": [], "months": [], "evidence_date": None, "source_urls": [], "basis": "inferred"},
    ],
    "interests": [
        {"label": "Wood-fired cooking", "kind": "style", "detail": "Several new places cook over wood.", "match_terms": ["wood-fired", "wood fired", "x"],
         "months": [], "source_urls": ["https://news.example/wood"], "basis": "sourced"},
        {"label": "Huckleberry desserts", "kind": "nonsense", "detail": "", "match_terms": ["huckleberry"], "months": [8], "source_urls": [], "basis": "sourced"},
    ],
}


class FakeRegionalGateway:
    submits = 0

    def submit_background(self, prompt, **kwargs):
        FakeRegionalGateway.submits += 1
        assert kwargs["tools"][0]["type"] == "web_search"
        assert "Mount Vernon" in prompt
        AIRequest.objects.create(request_id="req-region", provider="openai", model="test-model", task_category="structured")
        return {"request_id": "req-region", "response_id": "resp-region", "status": "queued"}

    def collect_background(self, request_id, response_id, response_schema=None):
        AIRequest.objects.filter(request_id=request_id).update(status="succeeded", estimated_cost_usd=Decimal("0.08"))
        return {"request_id": request_id, "provider": "openai", "model": "test-model", "structured_output": REGION_PAYLOAD}


def fake_download(url, **kwargs):
    return "image/png", PNG, MenuAsset.Status.OK, ""


@override_settings(MARKET_DATA=INLINE)
class PipelineTestCase(TestCase):
    def setUp(self):
        dispatch.clear_inline()
        FakeDiscoveryGateway.collect_calls = 0
        FakeDiscoveryGateway.submit_error = None
        FakeFirecrawl.started, FakeFirecrawl.status_calls, FakeFirecrawl.max_concurrent_seen = [], {}, 0
        FakeMenuGateway.image_error = None
        FakeMenuGateway.tag_error = None
        FakeMenuGateway.tag_calls = []
        FakeSerp.calls = []
        FakeRegionalGateway.submits = 0
        FakeOutscraper.reset()
        self.user = get_user_model().objects.create_user(username="staff", password="pw", is_staff=True)
        self.organization = Organization.objects.create(name="Group", slug="group")
        self.restaurant = Restaurant.objects.create(organization=self.organization, name="Sample Kitchen", city="Mount Vernon", created_by=self.user)
        ExternalBusinessIdentity.objects.create(restaurant=self.restaurant, provider="google_places", external_id=SUBJECT_ID, selected_at=timezone.now())
        PlaceSnapshot.objects.create(
            restaurant=self.restaurant, place_id=SUBJECT_ID, request_id="r", fields_requested=["id"],
            normalized_data={"display_name": "Sample Kitchen", "formatted_address": "1 Main St, Mount Vernon, WA", "city": "Mount Vernon", "region": "WA",
                             "latitude": 48.4201, "longitude": -122.3375, "website_uri": "https://sample.example/", "business_status": "OPERATIONAL",
                             "primary_type": "restaurant", "address_components": [{"types": ["country"], "shortText": "US"}]},
            expires_at=timezone.now() + timedelta(days=30),
        )

    def patches(self, **overrides):
        stack = ExitStack()
        targets = {
            "apps.market_data.services.competitors.AIGateway": FakeDiscoveryGateway,
            "apps.market_data.services.competitors.search_text_near": fake_search_text_near,
            "apps.market_data.services.competitors.fetch_place_details": fake_place_details,
            "apps.market_data.services.reviews.submit_venue_reviews": fake_reviews,
            "apps.market_data.services.outscraper_jobs.get_request_result": FakeOutscraper.result,
            "apps.market_data.services.crawl.FirecrawlService": FakeFirecrawl,
            "apps.market_data.services.menus.AIGateway": FakeMenuGateway,
            "apps.market_data.services.menu_tags.AIGateway": FakeMenuGateway,
            "apps.market_data.services.menus.download_image": fake_download,
            "apps.market_data.services.search.SerpApiService": FakeSerp,
            "apps.market_data.services.regional.AIGateway": FakeRegionalGateway,
        }
        targets.update(overrides)
        for target, replacement in targets.items():
            stack.enter_context(patch(target, replacement))
        return stack

    def run_pipeline(self, **kwargs):
        run = start_run(self.restaurant, user=self.user, **kwargs)
        dispatch.drain_inline()
        run.refresh_from_db()
        return run


class FullRunTests(PipelineTestCase):
    def test_price_menu_reuses_identical_input_even_on_force_refresh(self):
        from apps.market_data.services import menus

        venue = Venue.objects.create(google_place_id="reuse", name="Reuse Bistro", website="https://reuse.example/")
        restaurant = Restaurant.objects.create(organization=self.organization, name="Reuse Bistro", venue=venue)
        run = AcquisitionRun.objects.create(organization=self.organization, restaurant=restaurant, subject=venue,
                                            kind=AcquisitionRun.Kind.PRICE, force_refresh=True)
        snapshot = CrawlSnapshot.objects.create(venue=venue, start_url=venue.website, status="completed")
        page = WebPage.objects.create(venue=venue, snapshot=snapshot, url="https://reuse.example/menu", url_hash="u", content_hash="content",
                                      title="Menu", markdown="Dinner\nRibeye $40", kind="menu", fetched_at=timezone.now())
        digest = menus.input_hash([{"url": page.url, "content_hash": page.content_hash}], [])
        existing = ExtractedMenu.objects.create(venue=venue, input_hash=digest, status="complete")
        MenuItem.objects.create(menu=existing, name="Ribeye", category="Entrees", price_min=Decimal("40"))
        task = AcquisitionTask.objects.create(run=run, kind="menu", venue=venue)
        with patch("apps.market_data.services.menus.AIGateway") as gateway:
            outcome = menus.run_menu(task)
        self.assertEqual(outcome.status, AcquisitionTask.Status.CACHED)
        self.assertEqual(ExtractedMenu.objects.filter(venue=venue).count(), 1)
        gateway.assert_not_called()

    def test_full_run_collects_shared_data_for_subject_and_competitors(self):
        with self.patches():
            run = self.run_pipeline()
        self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE, run.tasks.values_list("kind", "status", "error"))
        subject = Venue.objects.get(google_place_id=SUBJECT_ID)
        self.restaurant.refresh_from_db()
        self.assertEqual(self.restaurant.venue, subject)

        statuses = dict(CompetitorEntry.objects.values_list("ai_name", "match_status"))
        self.assertNotIn("Sample Kitchen", statuses)  # the subject is never its own competitor
        self.assertEqual(statuses["Rival Grill"], "matched")
        self.assertEqual(statuses["Old Diner"], "closed")
        self.assertEqual(statuses["Far Away Bistro"], "too_far")
        self.assertEqual(statuses["Ghost Place"], "no_match")
        self.assertEqual(statuses["Second Rival"], "matched")
        second = Venue.objects.get(google_place_id="place-second")
        self.assertTrue(second.places_has_details)

        # Every kept business got reviews, a crawl, a menu and search results.
        for venue in (subject, Venue.objects.get(google_place_id="place-rival"), second):
            self.assertTrue(VenueReview.objects.filter(venue=venue).exists())
            self.assertTrue(CrawlSnapshot.objects.filter(venue=venue, status="completed").exists())
            self.assertTrue(SearchResult.objects.filter(venue=venue).exists())
            menu = ExtractedMenu.objects.get(venue=venue)
            self.assertEqual(menu.status, "complete")
        self.assertFalse(WebPage.objects.filter(url__endswith="/gone").exists())  # site 404 pages are dropped
        self.assertEqual(WebPage.objects.get(venue=subject, url__endswith="/menu").kind, "menu")

        menu = ExtractedMenu.objects.get(venue=subject)
        names = list(menu.items.values_list("name", flat=True))
        self.assertEqual(names.count("Smash Burger"), 1)  # duplicates merged
        self.assertIn("Chalkboard Special", names)  # image call items kept
        burger = menu.items.get(name="Smash Burger")
        self.assertEqual(burger.price_min, Decimal("16.00"))
        self.assertIsNone(menu.items.get(name="Pie").price_min)  # no invented price
        self.assertEqual(MenuAsset.objects.filter(venue=subject, status="ok").count(), 1)
        # Dishes are tagged on the cheap model; unknown tags are dropped and the tag call's cost is added to the menu task.
        self.assertEqual(burger.tags, ["comfort_food"])
        self.assertEqual(menu.items.get(name="Pie").tags, [])
        menu.refresh_from_db()
        self.assertEqual(menu.tags_version, 1)
        menu_task = run.tasks.get(kind="menu", venue=subject)
        self.assertIn("Tagged 1 dishes.", menu_task.detail)
        self.assertEqual(menu_task.estimated_cost_usd, Decimal("0.021"))

        # Region search runs once; the subject gets a news search; competitors only a general search.
        self.assertTrue(SearchResult.objects.filter(region__city="Mount Vernon").exists())
        self.assertFalse(run.tasks.filter(kind__in=["yelp", "tripadvisor"]).exists())  # no longer collected
        self.assertLessEqual(FakeOutscraper.max_in_flight, settings.MARKET_DATA["OUTSCRAPER_MAX_ACTIVE"])
        self.assertGreater(FakeOutscraper.max_in_flight, 0)
        engines = [engine for engine, query in FakeSerp.calls if "Second Rival" in query and not query.startswith("site:")]
        self.assertEqual(engines, ["google"])
        self.assertIn(("google_news", '"Sample Kitchen" Mount Vernon WA'), FakeSerp.calls)

        # One regional profile for the town; unsupported findings are kept as inferences, bad ones dropped.
        self.assertEqual(FakeRegionalGateway.submits, 1)
        profile = RegionalProfile.objects.get(region__city="Mount Vernon")
        basis = dict(profile.findings.exclude(section="local_interest").values_list("title", "basis"))
        self.assertEqual(basis, {"Samish Bay oysters": "sourced", "No late-night food": "inferred", "Tulip festival": "inferred"})
        self.assertEqual(profile.findings.get(title="Tulip festival").months, [4])
        self.assertEqual(profile.findings.get(title="Samish Bay oysters").dishes, ["oysters"])
        self.assertEqual(run.tasks.get(kind="region_profile").estimated_cost_usd, Decimal("0.08"))
        wood = profile.findings.get(section="local_interest", title="Wood-fired cooking")
        self.assertEqual((wood.kind, wood.basis, wood.dishes), ("style", "sourced", ["wood-fired", "wood fired"]))
        huck = profile.findings.get(title="Huckleberry desserts")
        self.assertEqual((huck.kind, huck.basis), ("", "inferred"))  # no sources: kept as an inference

        # Costs: configured amounts are summed; unconfigured ones are flagged unknown, never zeroed.
        details = run.tasks.filter(kind="details").first()
        self.assertEqual(details.estimated_cost_usd, Decimal("0.017"))
        self.assertTrue(run.tasks.filter(kind="crawl", cost_unknown=True).exists())

    def test_crawls_never_exceed_the_slot_limit(self):
        with self.patches(), override_settings(FIRECRAWL_MAX_ACTIVE_JOBS=2):
            self.run_pipeline()
        self.assertEqual(len(FakeFirecrawl.started), 3)
        self.assertLessEqual(FakeFirecrawl.max_concurrent_seen, 2)

    def test_second_run_reuses_cached_data_without_provider_calls(self):
        with self.patches():
            self.run_pipeline()
        dispatch.clear_inline()
        crawls_before, searches_before = len(FakeFirecrawl.started), len(FakeSerp.calls)
        with self.patches(**{
            "apps.market_data.services.competitors.AIGateway": None,
            "apps.market_data.services.competitors.search_text_near": None,
            "apps.market_data.services.reviews.submit_venue_reviews": None,
            "apps.market_data.services.outscraper_jobs.get_request_result": None,
            "apps.market_data.services.menus.AIGateway": None,
            "apps.market_data.services.menu_tags.AIGateway": None,
            "apps.market_data.services.regional.AIGateway": None,
        }):
            run = self.run_pipeline()
        self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE, list(run.tasks.values_list("kind", "status", "error")))
        self.assertEqual(len(FakeFirecrawl.started), crawls_before)
        self.assertEqual(len(FakeSerp.calls), searches_before)
        self.assertFalse(run.tasks.exclude(status__in=["cached", "succeeded"]).exists())
        self.assertEqual(run.tasks.get(kind="discover").status, "cached")
        self.assertEqual(run.tasks.get(kind="menu", venue__google_place_id=SUBJECT_ID).status, "cached")

    def test_forced_run_recrawls_but_reuses_reviews_searches_and_competitors(self):
        with self.patches():
            self.run_pipeline()
        dispatch.clear_inline()
        crawls_before, searches_before = len(FakeFirecrawl.started), len(FakeSerp.calls)
        with self.patches(**{
            "apps.market_data.services.competitors.AIGateway": None,
            "apps.market_data.services.competitors.search_text_near": None,
            "apps.market_data.services.competitors.fetch_place_details": None,
            "apps.market_data.services.reviews.submit_venue_reviews": None,
            "apps.market_data.services.outscraper_jobs.get_request_result": None,
            "apps.market_data.services.regional.AIGateway": None,
        }):
            run = self.run_pipeline(force_refresh=True)
        self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE, list(run.tasks.values_list("kind", "status", "error")))
        self.assertEqual(len(FakeSerp.calls), searches_before)
        self.assertGreater(len(FakeFirecrawl.started), crawls_before)
        for kind in ("discover", "reviews", "search", "region", "region_profile"):
            self.assertFalse(run.tasks.filter(kind=kind).exclude(status="cached").exists(), kind)

    def test_active_run_is_returned_instead_of_starting_a_duplicate(self):
        with self.patches():
            first = start_run(self.restaurant)
            second = start_run(self.restaurant)
        self.assertEqual(first.pk, second.pk)


class FailureHandlingTests(PipelineTestCase):
    def test_out_of_credits_blocks_the_provider_and_the_run(self):
        FakeDiscoveryGateway.submit_error = ProviderError("openai failed (429): credit_balance_exhausted", provider="openai", status_code=429, blocking=True)
        with self.patches():
            run = self.run_pipeline()
        self.assertEqual(run.status, AcquisitionRun.Status.BLOCKED)
        self.assertIn("credit_balance_exhausted", run.blocked_reason)
        self.assertEqual(run.tasks.get(kind="discover").status, "blocked")
        self.assertEqual(run.tasks.get(kind="menu").status, "blocked")  # later OpenAI work stops too
        self.assertEqual(run.tasks.get(kind="reviews").status, "succeeded")  # other providers continue

    def test_transient_error_is_retried_then_succeeds(self):
        calls = {"n": 0}

        def flaky_reviews(place_id, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ProviderError("outscraper reviews failed (503)", provider="outscraper", status_code=503, retryable=True)
            return fake_reviews(place_id)

        with self.patches(**{"apps.market_data.services.reviews.submit_venue_reviews": flaky_reviews}):
            run = self.run_pipeline()
        task = run.tasks.get(kind="reviews", venue__google_place_id=SUBJECT_ID)
        self.assertEqual(task.status, "succeeded")
        self.assertEqual(task.attempts, 1)

    def test_retries_stop_after_max_attempts_and_mark_a_gap(self):
        def broken(place_id, **kwargs):
            raise ProviderError("outscraper reviews failed (503)", provider="outscraper", status_code=503, retryable=True)

        with self.patches(**{"apps.market_data.services.reviews.submit_venue_reviews": broken}):
            run = self.run_pipeline()
        self.assertEqual(run.status, AcquisitionRun.Status.PARTIAL)
        task = run.tasks.get(kind="reviews", venue__google_place_id=SUBJECT_ID)
        self.assertEqual(task.status, "failed")
        self.assertEqual(task.attempts, settings.MARKET_DATA["MAX_ATTEMPTS"])

    def test_bad_image_batch_is_skipped_and_text_items_are_kept(self):
        FakeMenuGateway.image_error = ProviderError("openai menu extraction failed (400): invalid image", provider="openai", status_code=400)
        with self.patches():
            run = self.run_pipeline()
        menu = ExtractedMenu.objects.get(venue__google_place_id=SUBJECT_ID)
        self.assertEqual(menu.status, "partial")
        self.assertTrue(any("Image batch 1 skipped" in note for note in menu.coverage_notes))
        self.assertTrue(menu.items.filter(name="Smash Burger").exists())
        self.assertEqual(run.tasks.get(kind="menu", venue__google_place_id=SUBJECT_ID).status, "succeeded")

    def test_tagging_failure_keeps_the_menu_and_a_later_run_tags_the_cached_menu(self):
        FakeMenuGateway.tag_error = ProviderError("gemini failed (503)", provider="gemini", status_code=503)
        with self.patches():
            run = self.run_pipeline()
        task = run.tasks.get(kind="menu", venue__google_place_id=SUBJECT_ID)
        self.assertEqual(task.status, "succeeded")
        self.assertIn("Tagging skipped", task.detail)
        menu = ExtractedMenu.objects.get(venue__google_place_id=SUBJECT_ID)
        self.assertEqual(menu.tags_version, 0)

        dispatch.clear_inline()
        FakeMenuGateway.tag_error = None
        with self.patches(**{"apps.market_data.services.menus.AIGateway": None}):  # no new extraction, only tagging
            run = self.run_pipeline()
        task = run.tasks.get(kind="menu", venue__google_place_id=SUBJECT_ID)
        self.assertEqual(task.status, "cached")
        self.assertIn("Tagged 1 dishes.", task.detail)
        self.assertEqual(menu.items.get(name="Smash Burger").tags, ["comfort_food"])

    def test_out_of_credit_tagging_stops_after_the_first_menu(self):
        FakeMenuGateway.tag_error = ProviderError("gemini failed (402): payment required", provider="gemini", status_code=402, blocking=True)
        with self.patches():
            run = self.run_pipeline()
        self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE)
        self.assertEqual(len(FakeMenuGateway.tag_calls), 1)  # the other menus don't repeat a call that can't succeed
        details = list(run.tasks.filter(kind="menu").values_list("detail", flat=True))
        self.assertTrue(all("Tagging stopped" in d for d in details), details)

    def test_missing_website_skips_crawl_and_menu(self):
        PlaceSnapshot.objects.update(normalized_data={**PlaceSnapshot.objects.get().normalized_data, "website_uri": ""})
        with self.patches():
            run = self.run_pipeline()
        crawl = run.tasks.get(kind="crawl", venue__google_place_id=SUBJECT_ID)
        self.assertEqual(crawl.status, "skipped")
        self.assertFalse(run.tasks.filter(kind="menu", venue__google_place_id=SUBJECT_ID).exists())

    @override_settings(APPERTIVO_INTERNAL_TOOL_MODE=False)
    def test_production_mode_requires_a_budget_before_paid_calls(self):
        with self.patches():
            run = self.run_pipeline()
        self.assertEqual(run.status, AcquisitionRun.Status.BLOCKED)
        self.assertIn("budget", run.blocked_reason.lower())
        self.assertEqual(len(FakeFirecrawl.started), 0)

    def test_budget_reached_stops_further_paid_work(self):
        with self.patches():
            run = start_run(self.restaurant, budget_usd="0.01")
            task = run.tasks.get(kind="reviews")
            task.estimated_cost_usd = Decimal("0.02")
            task.save()
            dispatch.drain_inline()
        run.refresh_from_db()
        self.assertEqual(run.status, AcquisitionRun.Status.BLOCKED)
        self.assertIn("budget", run.blocked_reason.lower())


class WebhookAndStatusTests(PipelineTestCase):
    def sign(self, body, secret="whsec"):
        return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    @override_settings(FIRECRAWL_WEBHOOK_SECRET="whsec")
    def test_webhook_requires_a_valid_signature(self):
        body = json.dumps({"type": "crawl.completed", "id": "job-1"}).encode()
        response = self.client.post(reverse("market-data-firecrawl-webhook"), body, content_type="application/json", HTTP_X_FIRECRAWL_SIGNATURE="sha256=bad")
        self.assertEqual(response.status_code, 403)

    @override_settings(FIRECRAWL_WEBHOOK_SECRET="")
    def test_webhook_refuses_everything_without_a_configured_secret(self):
        body = b"{}"
        response = self.client.post(reverse("market-data-firecrawl-webhook"), body, content_type="application/json", HTTP_X_FIRECRAWL_SIGNATURE=self.sign(body, ""))
        self.assertEqual(response.status_code, 403)

    @override_settings(FIRECRAWL_WEBHOOK_SECRET="whsec")
    def test_signed_completion_wakes_the_waiting_crawl(self):
        with self.patches():
            run = start_run(self.restaurant)
        dispatch.clear_inline()
        task = run.tasks.get(kind="crawl")
        task.status, task.remote_job_id = AcquisitionTask.Status.WAITING, "job-77"
        task.save()
        body = json.dumps({"type": "crawl.completed", "id": "job-77", "success": True}).encode()
        response = self.client.post(reverse("market-data-firecrawl-webhook"), body, content_type="application/json", HTTP_X_FIRECRAWL_SIGNATURE=self.sign(body))
        self.assertEqual(response.status_code, 204)
        self.assertEqual([task_id for _, task_id in dispatch.pending_inline()], [task.pk])

    def test_restaurant_admin_action_queues_a_run_without_calling_providers(self):
        admin_user = get_user_model().objects.create_superuser(username="boss", password="pw")
        bare = Restaurant.objects.create(organization=self.organization, name="No Place Yet", created_by=self.user)
        self.client.force_login(admin_user)
        response = self.client.post(
            reverse("admin:restaurants_restaurant_changelist"),
            {"action": "start_acquisition_run", "_selected_action": [self.restaurant.pk, bare.pk]}, follow=True,
        )
        self.assertEqual(response.status_code, 200)
        run = AcquisitionRun.objects.get(restaurant=self.restaurant)
        self.assertEqual(run.initiated_by, admin_user)
        self.assertTrue(dispatch.pending_inline())  # queued for the worker, nothing executed yet
        self.assertEqual(run.tasks.exclude(status=AcquisitionTask.Status.QUEUED).count(), 0)
        self.assertFalse(AcquisitionRun.objects.filter(restaurant=bare).exists())
        text = response.content.decode()
        self.assertIn(f"acquisition run #{run.pk} queued", text)
        self.assertIn("Finish onboarding first", text)

    def test_status_view_is_staff_only(self):
        with self.patches():
            run = start_run(self.restaurant)
        url = reverse("market-data-run-status", args=[run.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        owner = get_user_model().objects.create_user(username="owner", password="pw")
        self.client.force_login(owner)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        data = self.client.get(url).json()
        self.assertEqual(data["run_id"], run.pk)
        self.assertEqual(data["subject"], "Sample Kitchen")

    def test_fresh_admin_action_sets_force_refresh(self):
        admin_user = get_user_model().objects.create_superuser(username="boss2", password="pw")
        self.client.force_login(admin_user)
        self.client.post(reverse("admin:restaurants_restaurant_changelist"),
                         {"action": "start_fresh_acquisition_run", "_selected_action": [self.restaurant.pk]})
        self.assertTrue(AcquisitionRun.objects.get(restaurant=self.restaurant).force_refresh)

    def test_report_view_is_staff_only_and_lists_pages_and_usage(self):
        with self.patches():
            run = start_run(self.restaurant)
            dispatch.drain_inline()
        url = reverse("market-data-run-report", args=[run.pk])
        owner = get_user_model().objects.create_user(username="owner2", password="pw")
        self.client.force_login(owner)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        data = self.client.get(url).json()
        subject = next(v for v in data["venues"] if v["venue"] == "Sample Kitchen")
        self.assertTrue(subject["pages"])
        self.assertIn("failed_urls", subject["crawl"])
        self.assertTrue(data["competitors"])
        self.assertIn("ai_requests", data["usage"])
        data_url = reverse("market-data-run-data", args=[run.pk])
        export = self.client.get(data_url).json()
        self.assertEqual(export["subject"]["name"], "Sample Kitchen")
        self.assertTrue(export["subject"]["menu"]["items"])
        self.assertTrue(export["competitors"])
        self.assertTrue(all(r["text"] == "Great burger" for r in export["subject"]["reviews"]))  # Google reviews only
        self.assertNotIn("platforms", export["subject"])
        self.assertEqual(export["region_profile"]["trade_area"], ["Mount Vernon", "Burlington", "La Conner"])
        self.client.force_login(owner)
        self.assertEqual(self.client.get(data_url).status_code, 302)

    def test_terminal_task_is_not_run_again(self):
        with self.patches():
            run = start_run(self.restaurant)
        task = run.tasks.get(kind="reviews")
        task.status = AcquisitionTask.Status.SUCCEEDED
        task.save()
        with patch("apps.market_data.services.reviews.submit_venue_reviews") as fetch:
            execute_task(task.pk)
        fetch.assert_not_called()
