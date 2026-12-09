"""Unit tests for social links, Yelp/Tripadvisor parsing and listing lookup, and regional findings."""
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Organization
from apps.integrations.services.provider_errors import ProviderError, error_from_response
from apps.integrations.services.outscraper import normalize_review, split_platform_payload
from apps.market_data.models import AcquisitionRun, AcquisitionTask, PlatformListing, SearchResult, SocialProfile, Venue, VenueReview, WebPage
from apps.market_data.services.outcomes import CostTally
from apps.market_data.services.platforms import pick_tripadvisor, run_tripadvisor, run_yelp
from apps.restaurants.models import Restaurant
from apps.market_data.services.regional import clean_finding
from apps.market_data.services.social import collect_social_links, parse_profile, title_names_venue


class SocialLinkTests(TestCase):
    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="p1", name="Max Dale's Steak & Chop House", city="Mount Vernon", region="WA")

    def test_profile_links_are_recognized_and_share_links_are_not(self):
        self.assertEqual(parse_profile("https://www.instagram.com/MaxDales/?hl=en")[:2], ("instagram", "maxdales"))
        self.assertEqual(parse_profile("https://m.facebook.com/maxdalessteakhouse")[:2], ("facebook", "maxdalessteakhouse"))
        self.assertEqual(parse_profile("https://www.tiktok.com/@maxdales")[:2], ("tiktok", "@maxdales"))
        self.assertEqual(parse_profile("https://www.youtube.com/@maxdales")[:2], ("youtube", "@maxdales"))
        for url in ("https://www.facebook.com/sharer/sharer.php?u=x", "https://www.instagram.com/p/abc123/", "https://twitter.com/intent/tweet",
                    "https://www.facebook.com/", "https://example.com/instagram", "https://www.facebook.com/groups/skagit"):
            self.assertIsNone(parse_profile(url), url)

    def test_search_results_count_only_when_the_title_names_the_restaurant(self):
        self.assertTrue(title_names_venue("Max Dale's Steak & Chop House (@maxdales) • Instagram", self.venue.name))
        self.assertFalse(title_names_venue("Facebook · Anupong Srisuk", self.venue.name))

    def test_collects_from_page_links_text_and_named_search_results(self):
        WebPage.objects.create(venue=self.venue, url="https://maxdales.com/", url_hash="a", content_hash="b", markdown="Follow us https://www.tiktok.com/@maxdales",
                               links=["https://www.instagram.com/maxdales/", "https://www.facebook.com/sharer.php?u=1"], fetched_at=timezone.now())
        SearchResult.objects.create(venue=self.venue, query="q", engine="google", position=2, title="Max Dale's Steak & Chop House | Facebook",
                                    link="https://www.facebook.com/maxdalessteakhouse", fetched_at=timezone.now())
        SearchResult.objects.create(venue=self.venue, query="q", engine="google", position=3, title="Someone's dinner post",
                                    link="https://www.facebook.com/someoneelse", fetched_at=timezone.now())
        self.assertEqual(collect_social_links(self.venue), 3)
        found = {(p.platform, p.handle, p.source) for p in SocialProfile.objects.filter(venue=self.venue)}
        self.assertEqual(found, {("instagram", "maxdales", "website"), ("tiktok", "@maxdales", "website"), ("facebook", "maxdalessteakhouse", "search")})
        collect_social_links(self.venue)  # running again updates, never duplicates
        self.assertEqual(SocialProfile.objects.filter(venue=self.venue).count(), 3)

    def test_unrelated_handles_are_dropped(self):
        """Run 4 kept a Facebook Q&A page, a diner's account, and partners linked from restaurant websites."""
        venue = Venue.objects.create(google_place_id="p5", name="La Conner Seafood & Prime Rib House", city="La Conner", region="WA")
        WebPage.objects.create(venue=venue, url="https://laconnerseafood.com/", url_hash="c", content_hash="d", markdown="", fetched_at=timezone.now(),
                               links=["https://www.instagram.com/laconnerseafood/", "https://www.instagram.com/shenaniganbryan/",
                                      "https://www.facebook.com/laconnerseafood", "https://www.tiktok.com/@laconnerevents"])
        for position, (title, link) in enumerate([
                ("La Conner Seafood & Prime Rib House - Facebook", "https://www.facebook.com/fb-answers/123"),
                ("La Conner Seafood & Prime Rib House dinner - Facebook", "https://www.facebook.com/saohin/posts/1")], start=1):
            SearchResult.objects.create(venue=venue, query="q", engine="google", position=position, title=title, link=link, fetched_at=timezone.now())
        SocialProfile.objects.create(venue=venue, platform="facebook", handle="saohin", url="https://www.facebook.com/saohin/", source="search", found_at=timezone.now())
        collect_social_links(venue)
        found = {(p.platform, p.handle) for p in SocialProfile.objects.filter(venue=venue)}
        # one website handle on TikTok is kept even without the name; earlier bad rows are removed
        self.assertEqual(found, {("instagram", "laconnerseafood"), ("facebook", "laconnerseafood"), ("tiktok", "@laconnerevents")})

    def test_a_lone_website_handle_gives_way_to_a_name_match_on_the_same_platform(self):
        venue = Venue.objects.create(google_place_id="p6", name="The Oyster & Thistle", city="La Conner", region="WA")
        WebPage.objects.create(venue=venue, url="https://theoysterandthistle.com/", url_hash="e", content_hash="f", markdown="", fetched_at=timezone.now(),
                               links=["https://www.instagram.com/simplysoundcatering/"])
        SearchResult.objects.create(venue=venue, query="q", engine="google", position=1, title="The Oyster & Thistle (@theoysterandthistle) • Instagram",
                                    link="https://www.instagram.com/theoysterandthistle/", fetched_at=timezone.now())
        collect_social_links(venue)
        self.assertEqual(list(SocialProfile.objects.filter(venue=venue).values_list("handle", flat=True)), ["theoysterandthistle"])


class PlatformParsingTests(TestCase):
    def test_nested_and_flat_payloads_split_into_business_and_reviews(self):
        nested = {"data": [{"name": "Max Dale's", "rating": 4.5, "reviews": 210, "reviews_data": [
            {"review_id": "r1", "review_rating": 5, "review_text": "Great", "review_datetime_utc": "11/02/2026 18:20:00", "author_title": "Jo Smith"}]}]}
        businesses, reviews = split_platform_payload(nested)
        self.assertEqual((businesses[0]["name"], len(reviews)), ("Max Dale's", 1))
        record = normalize_review(reviews[0])
        self.assertEqual((record["rating"], record["text"], record["published_at"].month), (5, "Great", 11))
        self.assertNotIn("author_title", record["raw"])  # reviewer details are not kept
        flat = {"data": [[{"review_id": "r2", "rating": "4", "text": "Fine", "date": "2026-10-01"}]]}
        businesses, reviews = split_platform_payload(flat)
        self.assertEqual((businesses, normalize_review(reviews[0])["rating"]), ([], 4.0))

    def test_documented_yelp_and_tripadvisor_review_rows(self):
        """Rows shaped like the examples in Outscraper's API docs (/yelp-reviews, /tripadvisor-reviews)."""
        yelp = {"id": "x", "status": "Success", "data": [[{"query": "max-dales", "business_name": "Max Dale's", "review_rating": 4,
                 "review_text": "Good", "review_photos": [], "review_tags": [], "owner_replies": [{"text": "Thanks!"}], "review_id": "mMzh"}]]}
        businesses, reviews = split_platform_payload(yelp)
        record = normalize_review(reviews[0])
        self.assertEqual((businesses, record["review_id"], record["owner_response"]), ([], "mMzh", "Thanks!"))
        link = "https://www.tripadvisor.com/ShowUserReviews-g1-d2-r945962867-Max_Dales.html"
        tripadvisor = {"data": [[{"query": "q", "review_link": link, "review_date": "2024-04-09", "author_title": "BertysMum",
                        "review_rating": 5, "review_title": "Great", "review_text": "Loved it", "owner_response": ""}]]}
        record = normalize_review(split_platform_payload(tripadvisor)[1][0])
        self.assertEqual((record["review_id"], record["source_url"], record["published_at"].year), (link, link, 2024))
        self.assertNotIn("author_title", record["raw"])


class ListingLookupTests(TestCase):
    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="p2", name="Cask & Cleaver Steakhouse", city="Mount Vernon", region="WA")

    def test_a_yelp_result_with_a_different_name_is_not_taken(self):
        from apps.market_data.services.platforms import pick_yelp

        other = [{"name": "Totally Different Diner", "url": "https://www.yelp.com/biz/diner", "rating": None, "review_count": None, "ranking": "", "address": "", "raw": {}}]
        url, note, business = pick_yelp(self.venue, other)
        self.assertEqual(url, "")
        self.assertIn("Totally Different Diner", note)

    def test_tripadvisor_search_takes_the_restaurant_review_link_whose_name_matches(self):
        page = "https://www.tripadvisor.com/Restaurant_Review-g58-d9-Reviews-Cask_Cleaver_Steakhouse-Mount_Vernon_Washington.html"
        results = [{"name": "", "url": "", "rating": 4.5, "review_count": 88, "ranking": "", "address": "", "raw": {},
                    "links": ["https://media.tacdn.com/x.jpg", page + "?ref=1"]}]
        url, note, business = pick_tripadvisor(self.venue, results)
        self.assertEqual((url, business["review_count"]), (page, 88))

    def test_a_same_named_place_in_another_town_is_rejected(self):
        """Run 4 matched Cask & Cleaver Steakhouse to Cask & Cleaver Brewing in British Columbia."""
        from apps.integrations.services.outscraper import parse_tripadvisor_search

        row = {"name": "Cask & Cleaver Brewing", "type": "EATERY", "review": {"count": 8, "rating": 5}, "address": "100 Mile House, British Columbia, Canada",
               "listing_url": "https://www.tripadvisor.com/Restaurant_Review-g182202-d26312040-Reviews-Cask_Cleaver_Brewing-100_Mile_House_Cariboo_British_Columbia.html"}
        results = parse_tripadvisor_search(ready([row]))
        self.assertEqual((results[0]["rating"], results[0]["review_count"]), (5, 8))  # nested review block is read
        url, note, business = pick_tripadvisor(self.venue, results)
        self.assertEqual(url, "")
        self.assertIn("100 Mile House", note)


def ready(rows):
    return {"id": "x", "status": "Success", "data": [rows]}


@override_settings(MARKET_DATA={**settings.MARKET_DATA, "OUTSCRAPER_MAX_ACTIVE": 1})
class PlatformRunTests(TestCase):
    """Async Outscraper flow: re-runs spend nothing on a listing already found; a failed review fetch keeps the URL."""

    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="p3", name="Max Dale's", city="Mount Vernon", region="WA")
        organization = Organization.objects.create(name="Group", slug="group")
        restaurant = Restaurant.objects.create(organization=organization, name="Max Dale's")
        self.make_run = lambda: AcquisitionRun.objects.create(organization=organization, restaurant=restaurant, subject=self.venue)
        for target, value in {"require_provider_permission": SimpleNamespace(retention_days=30)}.items():
            patcher = patch(f"apps.market_data.services.platforms.{target}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def task(self, kind):
        return AcquisitionTask.objects.create(run=self.make_run(), kind=kind, venue=self.venue)  # one task per kind and venue per run

    def step(self, task, result=None, **submits):
        """Run the handler once with the given fake submit functions and request result."""
        patches = [patch(f"apps.market_data.services.platforms.{name}", side_effect=value) for name, value in submits.items()]
        patches.append(patch("apps.market_data.services.outscraper_jobs.get_request_result", return_value=result))
        for item in patches:
            item.start()
        try:
            handler = run_yelp if task.kind == "yelp" else run_tripadvisor
            return handler(task)
        finally:
            for item in patches:
                item.stop()
            task.refresh_from_db()

    def test_search_then_reviews_and_a_failed_review_fetch_keeps_the_url(self):
        sent = lambda *args, **kwargs: ("req-1", None)
        task = self.task(AcquisitionTask.Kind.YELP)
        outcome = self.step(task, submit_yelp_search=sent)
        self.assertEqual((type(outcome).__name__, task.remote_job_id), ("Wait", "search:req-1"))
        self.assertEqual(type(self.step(task, result=None)).__name__, "Wait")  # still pending
        search_rows = [{"name": "Max Dale's", "business_url": "https://www.yelp.com/biz/max-dales-mount-vernon?osq=x", "rating": 4.2, "reviews": 300}]
        outcome = self.step(task, result=ready(search_rows), submit_platform_reviews=lambda *a, **k: ("req-2", None))
        self.assertEqual(task.remote_job_id, "reviews:req-2")
        listing = PlatformListing.objects.get(venue=self.venue, platform="yelp")
        self.assertEqual((listing.url, float(listing.rating), listing.expires_at <= timezone.now()), ("https://www.yelp.com/biz/max-dales-mount-vernon", 4.2, True))
        with patch("apps.market_data.services.outscraper_jobs.get_request_result", side_effect=ProviderError("x finished with failure", provider="outscraper", status_code=204, retryable=True)):
            with self.assertRaises(ProviderError):
                run_yelp(task)
        task.refresh_from_db()
        self.assertEqual(task.remote_job_id, "")  # released so the retry resubmits

        retry = self.task(AcquisitionTask.Kind.YELP)  # next run: no new search, straight to reviews
        self.step(retry, submit_yelp_search=AssertionError("searched again"), submit_platform_reviews=lambda *a, **k: ("req-3", None))
        review_rows = [{"query": "q", "review_id": "r1", "review_rating": 5, "review_text": "Great", "owner_replies": []}]
        outcome = self.step(retry, result=ready(review_rows))
        self.assertEqual(outcome.status, "succeeded")
        listing.refresh_from_db()
        self.assertEqual((listing.review_count, listing.found_via, listing.expires_at > timezone.now()), (300, "outscraper search", True))
        self.assertEqual(VenueReview.objects.filter(venue=self.venue, provider="yelp").count(), 1)
        self.assertEqual(self.step(self.task(AcquisitionTask.Kind.YELP), submit_platform_reviews=AssertionError("fetched again")).status, "cached")

    def test_not_found_is_remembered(self):
        task = self.task(AcquisitionTask.Kind.TRIPADVISOR)
        self.step(task, submit_tripadvisor_search=lambda *a, **k: ("req-1", None))
        self.assertEqual(self.step(task, result=ready([])).status, "succeeded")
        self.assertEqual(self.step(self.task(AcquisitionTask.Kind.TRIPADVISOR), submit_tripadvisor_search=AssertionError("searched again")).status, "cached")

    def test_only_the_configured_number_of_requests_are_in_flight(self):
        busy = AcquisitionTask.objects.create(run=self.make_run(), kind=AcquisitionTask.Kind.REVIEWS, venue=self.venue,
                                              remote_job_id="reviews:req-9", status=AcquisitionTask.Status.WAITING)
        task = self.task(AcquisitionTask.Kind.TRIPADVISOR)
        outcome = self.step(task, submit_tripadvisor_search=AssertionError("sent while the slot was busy"))
        self.assertIn("free Outscraper slot", outcome.detail)
        busy.status = AcquisitionTask.Status.SUCCEEDED
        busy.save()
        self.step(task, submit_tripadvisor_search=lambda *a, **k: ("req-1", None))
        self.assertEqual(task.remote_job_id, "search:req-1")


class OutscraperErrorTests(TestCase):
    def test_too_many_requests_is_retried(self):
        response = SimpleNamespace(status_code=400, json=lambda: {"error": True, "errorMessage": "Too many requests. Please try again later"}, text="", headers={})
        error = error_from_response("outscraper", response, "yelp_search")
        self.assertTrue(error.retryable)
        self.assertFalse(error.blocking)


class RegionalFindingTests(TestCase):
    def test_findings_without_enough_sources_become_inferences(self):
        base = {"title": "X", "detail": "", "dishes": [], "venues": [], "months": [], "evidence_date": None, "basis": "sourced"}
        self.assertEqual(clean_finding({**base, "section": "local_favorite", "source_urls": ["https://a.example/1"]})["basis"], "sourced")
        self.assertEqual(clean_finding({**base, "section": "local_favorite", "source_urls": ["not a url"]})["basis"], "inferred")
        two_domains = ["https://reddit.com/r/skagit/1", "https://www.goskagit.com/x"]
        self.assertEqual(clean_finding({**base, "section": "unmet_demand", "source_urls": two_domains})["basis"], "sourced")
        self.assertIsNone(clean_finding({**base, "section": "gossip", "source_urls": []}))
        self.assertIsNone(clean_finding({**base, "section": "identity", "title": " ", "source_urls": []}))


class OutOfTownCleanupTests(TestCase):
    def test_migration_drops_only_out_of_town_listings_and_their_reviews(self):
        from importlib import import_module

        from django.apps import apps as django_apps

        venue = Venue.objects.create(google_place_id="p9", name="Cask & Cleaver Steakhouse", city="Mount Vernon", region="WA")
        PlatformListing.objects.create(venue=venue, platform="tripadvisor", status="found", fetched_at=timezone.now(), expires_at=timezone.now(),
                                       url="https://www.tripadvisor.com/Restaurant_Review-g1-d2-Reviews-Cask_Cleaver_Brewing-100_Mile_House_British_Columbia.html")
        PlatformListing.objects.create(venue=venue, platform="yelp", status="found", fetched_at=timezone.now(), expires_at=timezone.now(),
                                       url="https://www.yelp.com/biz/cask-and-cleaver-steakhouse-mount-vernon")
        VenueReview.objects.create(venue=venue, provider="tripadvisor", external_id="t1", text="Canada")
        VenueReview.objects.create(venue=venue, provider="yelp", external_id="y1", text="Here")
        import_module("apps.market_data.migrations.0004_drop_out_of_town_platform_listings").drop_out_of_town(django_apps, None)
        self.assertEqual(list(PlatformListing.objects.values_list("platform", flat=True)), ["yelp"])
        self.assertEqual(list(VenueReview.objects.values_list("provider", flat=True)), ["yelp"])
