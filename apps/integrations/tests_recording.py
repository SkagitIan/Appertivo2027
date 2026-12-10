from unittest import mock

from django.test import TestCase, override_settings

from apps.integrations.models import IntegrationRequest
from apps.integrations.services import outscraper
from apps.integrations.services.provider_errors import bounded_raw, start_log, finish_log, update_log


def reviews_payload():
    return {"status": "Success", "data": [{"name": "Stevie's", "google_id": "g1", "reviews": 417, "reviews_data": [
        {"review_id": "a", "review_text": "great", "review_rating": 5, "review_datetime_utc": "10/25/2026 00:37:53", "author_title": "Private Name", "author_image": "http://x"},
        {"review_id": "b", "review_text": "", "review_rating": 4, "review_datetime_utc": "10/18/2026 01:36:49", "author_link": "http://y"}]}]}


class RecordingTests(TestCase):
    def test_async_outscraper_request_is_finalized_with_summary_and_slim_raw(self):
        log = start_log("outscraper", "reviews", {"query": "p"})
        finish_log(log, "started", response_metadata={"outscraper_request_id": "r-1"})
        response = mock.Mock(status_code=200)
        response.json.return_value = reviews_payload()
        with mock.patch("apps.integrations.services.outscraper.requests.get", return_value=response), self.settings(OUTSCRAPER_API_KEY="k"):
            outscraper.get_request_result("r-1", api_key="k")
        log.refresh_from_db()
        self.assertEqual(log.status, "succeeded")
        self.assertEqual((log.response_metadata["returned"], log.response_metadata["with_text"], log.response_metadata["place_reported_total"]), (2, 1, 417))
        raw = str(log.raw_response)
        self.assertIn("great", raw)
        self.assertNotIn("Private Name", raw)  # no author details are kept
        self.assertNotIn("author_image", raw)
        self.assertIsNotNone(log.retention_expires_at)

    def test_failed_outscraper_request_is_marked_failed(self):
        log = start_log("outscraper", "reviews", {"query": "p"})
        finish_log(log, "started", response_metadata={"outscraper_request_id": "r-2"})
        update_log("outscraper", "reviews", "outscraper_request_id", "r-2", "failed", error="boom")
        log.refresh_from_db()
        self.assertEqual((log.status, log.error_message), ("failed", "boom"))

    @override_settings(PROVIDER_RAW_MAX_BYTES=100)
    def test_oversized_payload_is_cut_to_a_marker(self):
        out = bounded_raw({"x": "y" * 500})
        self.assertTrue(out["truncated"])
        self.assertGreater(out["bytes"], 100)

    @override_settings(PROVIDER_RAW_STORE=False)
    def test_storage_can_be_turned_off(self):
        self.assertEqual(bounded_raw({"a": 1}), {})

    def test_update_log_never_raises_when_nothing_matches(self):
        self.assertIsNone(update_log("outscraper", "reviews", "outscraper_request_id", "missing", "succeeded"))
