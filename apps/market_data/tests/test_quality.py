from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Organization
from apps.market_data.models import AcquisitionRun, AcquisitionTask, ExtractedMenu, MenuItem, Venue, VenueReview
from apps.market_data.services.quality import score_run
from apps.restaurants.models import Restaurant


class QualityScorecardTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(name="Quality Org", slug="quality-org")
        self.venue = Venue.objects.create(google_place_id="quality-subject", name="Quality Subject", website="https://subject.example/")
        self.restaurant = Restaurant.objects.create(organization=self.organization, name="Quality Subject", venue=self.venue)

    def run(self, **kwargs):
        values = {
            "status": AcquisitionRun.Status.COMPLETE,
            "started_at": timezone.now() - timedelta(minutes=2),
            "finished_at": timezone.now(),
            **kwargs,
        }
        return AcquisitionRun.objects.create(
            organization=self.organization,
            restaurant=self.restaurant,
            subject=self.venue,
            **values,
        )

    def test_clean_price_run_passes_with_sourced_menu(self):
        run = self.run(kind=AcquisitionRun.Kind.PRICE)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.DISCOVER, status=AcquisitionTask.Status.SUCCEEDED)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.CRAWL, venue=self.venue, status=AcquisitionTask.Status.SUCCEEDED)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.MENU, venue=self.venue, status=AcquisitionTask.Status.SUCCEEDED)
        menu = ExtractedMenu.objects.create(venue=self.venue, input_hash="menu", status=ExtractedMenu.Status.COMPLETE)
        MenuItem.objects.create(menu=menu, name="Burger", source_url="https://subject.example/menu")

        result = score_run(run)

        self.assertEqual(result["overall"]["grade"], "pass")
        self.assertGreaterEqual(result["overall"]["score"], 90)

    def test_failed_menu_task_fails_the_run(self):
        run = self.run(kind=AcquisitionRun.Kind.PRICE, status=AcquisitionRun.Status.PARTIAL)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.DISCOVER, status=AcquisitionTask.Status.SUCCEEDED)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.MENU, venue=self.venue, status=AcquisitionTask.Status.FAILED, error="menu write failed")
        menu = ExtractedMenu.objects.create(venue=self.venue, input_hash="menu", status=ExtractedMenu.Status.PARTIAL)
        MenuItem.objects.create(menu=menu, name="Recovered", source_url="https://subject.example/menu")

        result = score_run(run)

        self.assertEqual(result["overall"]["grade"], "fail")
        self.assertGreaterEqual(result["overall"]["failures"], 1)
        checks = {check["key"]: check for check in result["checks"]}
        self.assertEqual(checks["menu_integrity"]["grade"], "pass")
        self.assertEqual(checks["core_lanes"]["grade"], "warn")

    def test_blocked_competitor_crawl_is_ignored_after_exclusion(self):
        rival = Venue.objects.create(google_place_id="blocked-rival", name="Blocked Rival", pricegap_site_blocked=True)
        run = self.run(kind=AcquisitionRun.Kind.PRICE, status=AcquisitionRun.Status.PARTIAL)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.DISCOVER, status=AcquisitionTask.Status.SUCCEEDED)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.CRAWL, venue=self.venue, status=AcquisitionTask.Status.SUCCEEDED)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.MENU, venue=self.venue, status=AcquisitionTask.Status.SUCCEEDED)
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.CRAWL, venue=rival, status=AcquisitionTask.Status.FAILED,
                                       error="Firecrawl returned HTTP 403")
        menu = ExtractedMenu.objects.create(venue=self.venue, input_hash="menu", status=ExtractedMenu.Status.COMPLETE)
        MenuItem.objects.create(menu=menu, name="Burger", source_url="https://subject.example/menu")

        result = score_run(run)

        checks = {check["key"]: check for check in result["checks"]}
        self.assertEqual(result["overall"]["grade"], "warn")  # partial, but no failed quality check
        self.assertEqual(result["overall"]["failures"], 0)
        self.assertEqual(checks["task_health"]["grade"], "pass")
        self.assertEqual(checks["core_lanes"]["grade"], "pass")
        self.assertEqual(checks["task_health"]["evidence"]["site_blocked_competitor_ignored"], 1)
        self.assertEqual(result["metrics"]["site_blocked_competitor_tasks_ignored"], 1)

    def test_review_coverage_warns_when_one_review_venue_has_no_text(self):
        rival = Venue.objects.create(google_place_id="quality-rival", name="Rival")
        run = self.run(kind=AcquisitionRun.Kind.FULL)
        for venue in (self.venue, rival):
            AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.REVIEWS, venue=venue, status=AcquisitionTask.Status.SUCCEEDED)
        VenueReview.objects.create(venue=self.venue, external_id="r1", text="Good food")

        result = score_run(run)

        checks = {check["key"]: check for check in result["checks"]}
        self.assertEqual(checks["review_coverage"]["grade"], "warn")
        self.assertEqual(checks["review_coverage"]["evidence"]["venues_with_text"], 1)
