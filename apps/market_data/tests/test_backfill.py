from datetime import datetime, timezone as tz
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.market_data.models import Venue, VenueReview
from apps.market_data.services import backfill


def payload(days_ago_dates):
    return [{"reviews_data": [{"review_id": f"r{i}", "review_rating": 5, "review_text": text, "review_timestamp": int(d.timestamp()), "review_link": "", "owner_answer": ""}
                              for i, (d, text) in enumerate(days_ago_dates)]}]


class BackfillTests(TestCase):
    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="place1", name="Max")
        patcher = mock.patch("apps.market_data.services.reviews.require_provider_permission", return_value=mock.Mock(retention_days=30))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_plan_is_free_and_capped(self):
        with override_settings(MARKET_DATA={**__import__("django.conf").conf.settings.MARKET_DATA, "BACKFILL_MAX_REVIEWS": 200, "BACKFILL_DAYS": 120}):
            info = backfill.plan(self.venue, days=120, limit=5000)
        self.assertEqual((info["days"], info["review_cap"], info["calls"], info["only_with_text"]), (120, 200, 1, True))

    def test_run_requests_only_text_reviews_stores_them_and_refuses_a_second_request(self):
        from django.utils import timezone
        recent = timezone.now() - __import__("datetime").timedelta(days=10)
        submitted = {}

        def submit(place, *, limit, start_date, ignore_empty):
            submitted.update(place=place, limit=limit, ignore_empty=ignore_empty)
            from apps.integrations.models import IntegrationRequest
            return "req1", IntegrationRequest.objects.create(provider="outscraper", operation="reviews", request_id="x1", request_metadata={"query": place})

        result = backfill.run_backfill(self.venue, 120, 150, submit=submit, fetch=lambda rid: payload([(recent, "Great"), (recent, "")]), sleep=lambda s: None)
        self.assertEqual(submitted, {"place": "place1", "limit": 150, "ignore_empty": True})
        self.assertEqual((result["received"], result["new"]), (1, 1))  # the empty one is dropped by the parser
        self.assertEqual(VenueReview.objects.filter(venue=self.venue).count(), 1)
        with self.assertRaises(backfill.BackfillRefused):
            backfill.run_backfill(self.venue, 120, 150, submit=submit, fetch=lambda rid: payload([]), sleep=lambda s: None)

    def test_dry_run_command_makes_no_request(self):
        out = StringIO()
        with mock.patch("apps.market_data.services.backfill.submit_venue_reviews") as submit:
            call_command("backfill_reviews", venue="place1", dry_run=True, stdout=out)
        submit.assert_not_called()
        self.assertIn("Dry run", out.getvalue())


class ReviewAdminTests(TestCase):
    def test_staff_can_see_stored_reviews_and_counts_per_venue(self):
        from django.contrib.auth import get_user_model

        from apps.market_data.models import Venue, VenueReview

        venue = Venue.objects.create(google_place_id="p-admin", name="Max Dale's")
        VenueReview.objects.create(venue=venue, external_id="a", rating=4, text="Great steak")
        VenueReview.objects.create(venue=venue, external_id="b", rating=5, text="")
        staff = get_user_model().objects.create_superuser(username="boss", password="pw-12345-xyz")
        self.client.force_login(staff)
        self.assertContains(self.client.get("/admin/market_data/venuereview/"), "Great steak")
        self.assertContains(self.client.get("/admin/market_data/venue/"), "Reviews with text")
