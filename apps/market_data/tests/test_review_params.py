from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.integrations.services import outscraper


class ReviewParamTests(SimpleTestCase):
    def test_submit_asks_outscraper_to_skip_empty_reviews(self):
        with patch("apps.competitive_analysis.services.policies.require_provider_permission"), \
                patch.object(outscraper, "submit_request", return_value=("id", None)) as submit:
            outscraper.submit_venue_reviews("p", limit=50, start_date=date(2026, 1, 1))
            self.assertEqual(submit.call_args.args[1]["ignoreEmpty"], "true")
            outscraper.submit_venue_reviews("p", limit=50, start_date=date(2026, 1, 1), ignore_empty=False)
            self.assertNotIn("ignoreEmpty", submit.call_args.args[1])

    def test_parse_drops_reviews_without_text(self):
        payload = {"data": [{"reviews_data": [
            {"review_id": "a", "review_text": "Great steak", "review_rating": 5},
            {"review_id": "b", "review_text": "   ", "review_rating": 4},
            {"review_id": "c", "review_text": None, "review_rating": 3}]}]}
        kept = outscraper.parse_venue_reviews(payload, start_date=date(2000, 1, 1), end_date=date(2100, 1, 1))
        self.assertEqual([r["review_id"] for r in kept], ["a"])
        both = outscraper.parse_venue_reviews(payload, start_date=date(2000, 1, 1), end_date=date(2100, 1, 1), ignore_empty=False)
        self.assertEqual(len(both), 3)
