from django.test import TestCase
from django.utils import timezone

from apps.market_data.models import Venue, VenueReview
from apps.market_data.services.usable import with_text_reviews


class UsableCompetitorTests(TestCase):
    def test_keeps_venues_with_text_or_unfetched_and_drops_empty_ones(self):
        now = timezone.now()
        texted = Venue.objects.create(google_place_id="a", name="A", reviews_fetched_at=now)
        VenueReview.objects.create(venue=texted, external_id="r1", text="good", published_at=now)
        silent = Venue.objects.create(google_place_id="b", name="B", reviews_fetched_at=now)
        VenueReview.objects.create(venue=silent, external_id="r2", text="", published_at=now)
        unknown = Venue.objects.create(google_place_id="c", name="C")  # reviews never collected
        self.assertEqual({v.name for v in with_text_reviews([texted, silent, unknown])}, {"A", "C"})
