"""Unit tests for social links, Yelp/Tripadvisor parsing and listing lookup, and regional findings."""
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Organization
from apps.integrations.services.provider_errors import ProviderError, error_from_response
from apps.market_data.models import AcquisitionRun, AcquisitionTask, PlatformListing, SearchResult, SocialProfile, Venue, VenueReview, WebPage
from apps.market_data.services.runner import execute_task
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


class RemovedPlatformLaneTests(TestCase):
    def test_a_waiting_yelp_task_from_before_the_removal_is_skipped_without_a_provider_call(self):
        venue = Venue.objects.create(google_place_id="p7", name="Max Dale's", city="Mount Vernon", region="WA")
        organization = Organization.objects.create(name="Group", slug="group")
        restaurant = Restaurant.objects.create(organization=organization, name="Max Dale's")
        run = AcquisitionRun.objects.create(organization=organization, restaurant=restaurant, subject=venue)
        task = AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.YELP, venue=venue, status=AcquisitionTask.Status.WAITING,
                                              remote_job_id="search:req-1")
        with patch("apps.market_data.services.outscraper_jobs.get_request_result", side_effect=AssertionError("polled")):
            execute_task(task.pk)
        task.refresh_from_db()
        self.assertEqual((task.status, task.remote_job_id), ("skipped", ""))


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
