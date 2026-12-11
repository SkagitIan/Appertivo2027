from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import RateLimitHit
from apps.integrations.models import IntegrationRequest
from apps.market_data.maintenance import purge_expired
from apps.market_data.models import Venue, VenueReview


class PurgeTests(TestCase):
    def test_expired_payloads_and_old_rate_rows_go_but_fresh_ones_stay(self):
        now = timezone.now()
        old = IntegrationRequest.objects.create(provider="x", operation="o", request_id="1", status="succeeded", raw_response={"a": 1}, retention_expires_at=now - timedelta(days=1))
        fresh = IntegrationRequest.objects.create(provider="x", operation="o", request_id="2", status="succeeded", raw_response={"a": 1}, retention_expires_at=now + timedelta(days=1))
        stale_hit = RateLimitHit.objects.create(scope="s", key="k")
        RateLimitHit.objects.filter(pk=stale_hit.pk).update(created_at=now - timedelta(days=3))
        RateLimitHit.objects.create(scope="s", key="k")
        counts = purge_expired()
        old.refresh_from_db(), fresh.refresh_from_db()
        self.assertEqual(old.raw_response, {})
        self.assertEqual(fresh.raw_response, {"a": 1})
        self.assertEqual(counts["rate_limit_rows"], 1)
        self.assertEqual(RateLimitHit.objects.count(), 1)

    def test_reviews_are_kept_unless_asked(self):
        venue = Venue.objects.create(google_place_id="p", name="V")
        VenueReview.objects.create(venue=venue, external_id="1", text="t", content_expires_at=timezone.now() - timedelta(days=1))
        purge_expired()
        self.assertEqual(VenueReview.objects.count(), 1)
        purge_expired(reviews=True)
        self.assertEqual(VenueReview.objects.count(), 0)
