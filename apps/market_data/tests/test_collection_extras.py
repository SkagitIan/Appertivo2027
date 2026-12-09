"""Unit tests for social links, Yelp/Tripadvisor parsing and listing lookup, and regional findings."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Organization
from apps.integrations.services.outscraper import normalize_review, split_platform_payload
from apps.market_data.models import AcquisitionRun, AcquisitionTask, PlatformListing, SearchResult, SocialProfile, Venue, VenueReview, WebPage
from apps.market_data.services.outcomes import CostTally
from apps.market_data.services.platforms import find_tripadvisor_url, find_yelp_url, run_tripadvisor, run_yelp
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

    def test_saved_search_results_are_used_before_any_paid_search(self):
        for position, link in enumerate(["https://www.yelp.com/biz/cask-and-cleaver-mount-vernon?osq=x",
                                         "https://www.tripadvisor.com/Restaurant_Review-g58-d1-Reviews-Cask_Cleaver-Mount_Vernon.html"], start=1):
            SearchResult.objects.create(venue=self.venue, query="q", engine="google", position=position, link=link, fetched_at=timezone.now())
        with patch("apps.market_data.services.platforms.search_yelp", side_effect=AssertionError), \
                patch("apps.market_data.services.platforms.search_tripadvisor", side_effect=AssertionError):
            self.assertEqual(find_yelp_url(self.venue, CostTally())[0], "https://www.yelp.com/biz/cask-and-cleaver-mount-vernon")
            self.assertTrue(find_tripadvisor_url(self.venue, CostTally())[0].endswith("Cask_Cleaver-Mount_Vernon.html"))

    def test_a_yelp_result_with_a_different_name_is_not_taken(self):
        other = [{"name": "Totally Different Diner", "url": "https://www.yelp.com/biz/diner", "rating": None, "review_count": None, "ranking": "", "address": "", "raw": {}}]
        with patch("apps.market_data.services.platforms.search_yelp", return_value=(other, None)):
            url, via, note, business = find_yelp_url(self.venue, CostTally())
        self.assertEqual(url, "")
        self.assertIn("Totally Different Diner", note)

    def test_tripadvisor_search_takes_the_restaurant_review_link_whose_name_matches(self):
        page = "https://www.tripadvisor.com/Restaurant_Review-g58-d9-Reviews-Cask_Cleaver_Steakhouse-Mount_Vernon_Washington.html"
        results = [{"name": "", "url": "", "rating": 4.5, "review_count": 88, "ranking": "", "address": "", "raw": {},
                    "links": ["https://media.tacdn.com/x.jpg", page + "?ref=1"]}]
        with patch("apps.market_data.services.platforms.search_tripadvisor", return_value=(results, None)) as search:
            url, via, note, business = find_tripadvisor_url(self.venue, CostTally())
        self.assertEqual((url, via, business["review_count"]), (page, "outscraper search", 88))
        self.assertEqual(search.call_args.args[0], "Cask & Cleaver Steakhouse Mount Vernon WA")


class PlatformRunTests(TestCase):
    """Re-runs spend nothing on a listing already found; a failed review fetch keeps the URL."""

    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="p3", name="Max Dale's", city="Mount Vernon", region="WA")
        organization = Organization.objects.create(name="Group", slug="group")
        restaurant = Restaurant.objects.create(organization=organization, name="Max Dale's")
        self.make_run = lambda: AcquisitionRun.objects.create(organization=organization, restaurant=restaurant, subject=self.venue)
        policy = patch("apps.market_data.services.platforms.require_provider_permission", return_value=SimpleNamespace(retention_days=30))
        policy.start()
        self.addCleanup(policy.stop)

    def task(self, kind):
        return AcquisitionTask.objects.create(run=self.make_run(), kind=kind, venue=self.venue)  # one task per kind and venue per run

    def test_failed_review_fetch_keeps_the_url_so_the_next_run_skips_the_search(self):
        found = ([{"name": "Max Dale's", "url": "https://www.yelp.com/biz/max-dales-mount-vernon?osq=x", "rating": 4.2, "review_count": 300,
                   "ranking": "", "address": "", "raw": {}}], None)
        with patch("apps.market_data.services.platforms.search_yelp", return_value=found), \
                patch("apps.market_data.services.platforms.fetch_platform_reviews", side_effect=RuntimeError("timed out")):
            with self.assertRaises(RuntimeError):
                run_yelp(self.task(AcquisitionTask.Kind.YELP))
        listing = PlatformListing.objects.get(venue=self.venue, platform="yelp")
        self.assertEqual((listing.url, float(listing.rating)), ("https://www.yelp.com/biz/max-dales-mount-vernon", 4.2))
        review = {"review_id": "r1", "rating": 5, "text": "Great", "published_at": None, "owner_response": "", "source_url": "", "raw": {}}
        with patch("apps.market_data.services.platforms.search_yelp", side_effect=AssertionError("searched again")), \
                patch("apps.market_data.services.platforms.fetch_platform_reviews", return_value=(None, [review], None)):
            outcome = run_yelp(self.task(AcquisitionTask.Kind.YELP))
        self.assertEqual(outcome.status, "succeeded")
        listing.refresh_from_db()
        self.assertEqual((listing.review_count, listing.found_via), (300, "outscraper search"))
        self.assertEqual(VenueReview.objects.filter(venue=self.venue, provider="yelp").count(), 1)
        with patch("apps.market_data.services.platforms.fetch_platform_reviews", side_effect=AssertionError("fetched again")):
            self.assertEqual(run_yelp(self.task(AcquisitionTask.Kind.YELP)).status, "cached")

    def test_not_found_is_remembered(self):
        with patch("apps.market_data.services.platforms.search_tripadvisor", return_value=([], None)):
            run_tripadvisor(self.task(AcquisitionTask.Kind.TRIPADVISOR))
        with patch("apps.market_data.services.platforms.search_tripadvisor", side_effect=AssertionError("searched again")):
            self.assertEqual(run_tripadvisor(self.task(AcquisitionTask.Kind.TRIPADVISOR)).status, "cached")


class RegionalFindingTests(TestCase):
    def test_findings_without_enough_sources_become_inferences(self):
        base = {"title": "X", "detail": "", "dishes": [], "venues": [], "months": [], "evidence_date": None, "basis": "sourced"}
        self.assertEqual(clean_finding({**base, "section": "local_favorite", "source_urls": ["https://a.example/1"]})["basis"], "sourced")
        self.assertEqual(clean_finding({**base, "section": "local_favorite", "source_urls": ["not a url"]})["basis"], "inferred")
        two_domains = ["https://reddit.com/r/skagit/1", "https://www.goskagit.com/x"]
        self.assertEqual(clean_finding({**base, "section": "unmet_demand", "source_urls": two_domains})["basis"], "sourced")
        self.assertIsNone(clean_finding({**base, "section": "gossip", "source_urls": []}))
        self.assertIsNone(clean_finding({**base, "section": "identity", "title": " ", "source_urls": []}))
