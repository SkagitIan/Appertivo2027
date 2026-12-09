"""Unit tests for adapters and helpers used by the acquisition pipeline."""
import hashlib
import hmac
import socket
from datetime import timedelta
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.integrations.services.firecrawl import FirecrawlService, verify_webhook_signature
from apps.integrations.services.provider_errors import error_from_response
from apps.integrations.services.serpapi import normalize_results
from apps.market_data.models import MenuAsset, Venue
from apps.market_data.services.competitors import best_match, distance_meters
from apps.market_data.services.menus import download_image, sniff_image
from apps.market_data.services.pages import classify_page
from apps.market_data.services.reviews import review_window


def response(status, body=None, headers=None, text=""):
    mock = Mock(status_code=status, headers=headers or {}, text=text)
    mock.json.return_value = body if body is not None else {}
    return mock


class ErrorClassificationTests(SimpleTestCase):
    def test_out_of_credit_is_blocking_not_retryable(self):
        error = error_from_response("openai", response(429, {"error": {"code": "credit_balance_exhausted"}}))
        self.assertTrue(error.blocking)
        self.assertFalse(error.retryable)

    def test_payment_required_is_blocking(self):
        self.assertTrue(error_from_response("firecrawl", response(402, {"error": "Insufficient credits"})).blocking)

    def test_rate_limit_is_retryable_and_keeps_retry_after(self):
        error = error_from_response("firecrawl", response(429, {"error": "Rate limit exceeded. Upgrade your plan"}, {"Retry-After": "12"}))
        self.assertTrue(error.retryable)
        self.assertFalse(error.blocking)
        self.assertEqual(error.retry_after, 12)

    def test_bad_request_is_neither(self):
        error = error_from_response("openai", response(400, {"error": "invalid image"}))
        self.assertFalse(error.retryable or error.blocking)


    def test_background_response_out_of_credit_blocks(self):
        from apps.ai_engine.services.gateway import BackgroundResponseFailed
        from apps.market_data.services.runner import _classify

        exc = BackgroundResponseFailed('OpenAI background response ended failed: {"type": "insufficient_quota", "code": "credit_balance_exhausted"}', status="failed")
        self.assertEqual(_classify(exc)[0], "block")
        self.assertEqual(_classify(BackgroundResponseFailed("server_error", status="failed"))[0], "retry")

class FirecrawlAdapterTests(SimpleTestCase):
    def test_crawl_body_always_sets_a_page_limit(self):
        body = FirecrawlService(api_key="k").crawl_body("https://a.example/", limit=25, depth=2)
        self.assertEqual(body["limit"], 25)
        self.assertEqual(body["maxDiscoveryDepth"], 2)
        self.assertIn(r"^/$", body["includePaths"])
        self.assertEqual(body["sitemap"], "include")
        self.assertNotIn("webhook", body)
        with self.assertRaises(ValueError):
            FirecrawlService(api_key="k").crawl_body("https://a.example/", limit=0, depth=2)

    def test_crawl_stays_on_site_and_allows_the_location_page(self):
        body = FirecrawlService(api_key="k").crawl_body("https://chain.example/restaurant/cap-sante.v2/", limit=5, depth=2)
        self.assertFalse(body["allowExternalLinks"])
        self.assertEqual(body["includePaths"][0], r"^/restaurant/cap-sante\.v2")
        root = FirecrawlService(api_key="k").crawl_body("https://a.example/", limit=5, depth=2)
        self.assertEqual(root["includePaths"][0], r"^/$")

    def test_crawl_start_url_keeps_location_path_and_drops_tracking(self):
        from apps.market_data.services.crawl import crawl_start_url

        self.assertEqual(crawl_start_url("https://r.example/en-us/wa/burlington/97030?utm_source=google#x"), "https://r.example/en-us/wa/burlington/97030")
        self.assertEqual(crawl_start_url("http://maxdales.com"), "http://maxdales.com/")
        self.assertEqual(crawl_start_url("not a url"), "")

    def test_menu_pages_need_menu_evidence_not_just_a_title(self):
        from apps.market_data.services.pages import prepare_pages

        pages = [
            {"url": "https://g.example/about", "title": "About | Iron Mountain Bar & Grill", "markdown": "Family owned since 1990. Come watch the game."},
            {"url": "https://g.example/menu", "title": "Menu", "markdown": "Burgers\nClassic Burger $14\nFries $5"},
            {"url": "https://g.example/specials", "title": "Specials", "markdown": "Entrees\nPrime rib $32\nSalmon $28"},
        ]
        self.assertEqual([p["url"] for p in prepare_pages(pages, purpose="menu")], ["https://g.example/menu", "https://g.example/specials"])

    def test_webhook_registration_when_configured(self):
        body = FirecrawlService(api_key="k").crawl_body("https://a.example/", limit=5, depth=1, webhook_url="https://app/hook", webhook_metadata={"task_id": 3})
        self.assertEqual(body["webhook"], {"url": "https://app/hook", "metadata": {"task_id": 3}, "events": ["completed"]})

    def test_get_crawl_follows_next_until_an_empty_page(self):
        session = Mock()
        session.get.side_effect = [
            response(200, {"status": "completed", "creditsUsed": 3, "data": [{"markdown": "a"}], "next": "https://api/next1"}),
            response(200, {"data": [{"markdown": "b"}], "next": "https://api/next2"}),
            response(200, {"data": [], "next": "https://api/next3"}),
        ]
        result = FirecrawlService(api_key="k", session=session).get_crawl("job")
        self.assertEqual([page["markdown"] for page in result["pages"]], ["a", "b"])
        self.assertEqual(session.get.call_count, 3)

    def test_get_crawl_does_not_page_while_running(self):
        session = Mock()
        session.get.return_value = response(200, {"status": "scraping", "completed": 4, "data": [{"markdown": "a"}], "next": "https://api/n"})
        result = FirecrawlService(api_key="k", session=session).get_crawl("job")
        self.assertEqual(result["pages"], [])
        self.assertEqual(session.get.call_count, 1)

    def test_signature_verification(self):
        body = b'{"type":"crawl.completed"}'
        good = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_webhook_signature(body, good, "secret"))
        self.assertFalse(verify_webhook_signature(body, good, "other"))
        self.assertFalse(verify_webhook_signature(body, "", "secret"))
        self.assertFalse(verify_webhook_signature(body, good, ""))


class SerpNormalizeTests(SimpleTestCase):
    def test_google_and_news_results(self):
        google = normalize_results("google", {"organic_results": [{"position": 1, "title": "T", "link": "https://a", "snippet": "S", "source": "A"}, {"title": "no link"}]})
        self.assertEqual(len(google), 1)
        news = normalize_results("google_news", {"news_results": [{"position": 2, "title": "N", "link": "https://n", "source": {"name": "Paper"}, "date": "1 day ago"},
                                                                  {"position": 3, "stories": [{"title": "Grouped", "link": "https://g", "source": {"name": "Wire"}}]}]})
        self.assertEqual([row["source"] for row in news], ["Paper", "Wire"])
        self.assertEqual(news[0]["published_text"], "1 day ago")


class HelperTests(SimpleTestCase):
    def test_page_classification(self):
        self.assertEqual(classify_page("https://a.example/", "Home", ""), "home")
        self.assertEqual(classify_page("https://a.example/dinner-menu", "Dinner", ""), "menu")
        self.assertEqual(classify_page("https://a.example/files/lunch-menu.pdf", "", ""), "menu")
        self.assertEqual(classify_page("https://a.example/catering", "Catering", ""), "catering")
        self.assertEqual(classify_page("https://a.example/our-story", "Our Story", ""), "about")
        self.assertEqual(classify_page("https://a.example/x", "X", "$1 $2 $3 $4 $5"), "menu")

    def test_image_signatures(self):
        self.assertEqual(sniff_image(b"\xff\xd8\xff\xe0rest"), "image/jpeg")
        self.assertEqual(sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "image/webp")
        self.assertEqual(sniff_image(b"<html>not an image"), "")

    def test_private_addresses_are_never_fetched(self):
        with patch("apps.market_data.services.menus.socket.getaddrinfo", return_value=[(socket.AF_INET, 0, 0, "", ("10.0.0.5", 443))]):
            http = Mock()
            _, _, status, _ = download_image("https://internal.example/menu.png", max_bytes=100, timeout=1, http=http)
        self.assertEqual(status, MenuAsset.Status.DOWNLOAD_FAILED)
        http.get.assert_not_called()

    def test_oversized_and_invalid_images(self):
        public = [(socket.AF_INET, 0, 0, "", ("93.184.216.34", 443))]
        big = Mock(status_code=200)
        big.iter_content.return_value = [b"\x89PNG\r\n\x1a\n" + b"0" * 200]
        big.__enter__ = Mock(return_value=big)
        big.__exit__ = Mock(return_value=False)
        html = Mock(status_code=200)
        html.iter_content.return_value = [b"<html></html>"]
        html.__enter__ = Mock(return_value=html)
        html.__exit__ = Mock(return_value=False)
        with patch("apps.market_data.services.menus.socket.getaddrinfo", return_value=public):
            self.assertEqual(download_image("https://a/m.png", max_bytes=100, timeout=1, http=Mock(get=Mock(return_value=big)))[2], MenuAsset.Status.TOO_LARGE)
            self.assertEqual(download_image("https://a/m.png", max_bytes=1000, timeout=1, http=Mock(get=Mock(return_value=html)))[2], MenuAsset.Status.INVALID)

    def test_distance(self):
        self.assertIsNone(distance_meters(None, 1, 2, 3))
        self.assertAlmostEqual(distance_meters(48.42, -122.33, 47.66, -117.43) / 1000, 373, delta=10)

    def test_best_match_rejects_different_names(self):
        entry = Mock(ai_name="Rival Grill", ai_address="2 Main St")
        match, _ = best_match(entry, [{"displayName": {"text": "Totally Unrelated Tavern"}, "formattedAddress": "99 Other"}])
        self.assertIsNone(match)
        match, score = best_match(entry, [{"displayName": {"text": "Rival Grill"}, "formattedAddress": "2 Main St, Town"}])
        self.assertIsNotNone(match)
        self.assertGreater(score, 0.9)


class ReviewWindowTests(TestCase):
    def test_window_rules(self):
        venue = Venue(google_place_id="p", name="V")
        start, end, incremental = review_window(venue)
        self.assertFalse(incremental)
        self.assertEqual((end - start).days, 90)
        venue.reviews_fetched_at = timezone.now() - timedelta(days=3)
        self.assertIsNone(review_window(venue))  # fresh
        venue.reviews_fetched_at = timezone.now() - timedelta(days=20)
        start, _, incremental = review_window(venue)
        self.assertTrue(incremental)
        self.assertEqual((timezone.now().date() - start).days, 21)
        self.assertFalse(review_window(venue, force=True)[2])


@override_settings(AI_PROVIDER_SETTINGS={"openai": {"enabled": True, "api_key": "k", "default_model": "m", "base_url": "https://api", "timeout": 5, "max_retries": 0}})
class GatewayOpenAITests(TestCase):
    def test_body_includes_tools_and_inline_images(self):
        body = AIGateway._openai_body("m", "prompt", "", {"type": "object"}, 100, tools=[{"type": "web_search"}], images=[("image/png", b"abc")], background=True)
        content = body["input"][0]["content"]
        self.assertEqual(content[1]["image_url"], "data:image/png;base64,YWJj")
        self.assertEqual(body["tools"], [{"type": "web_search"}])
        self.assertTrue(body["background"])

    def test_out_of_credit_is_not_retried(self):
        error = Mock()
        error.response = Mock(status_code=429, text='{"error":{"code":"credit_balance_exhausted"}}')
        import requests
        exc = requests.HTTPError(response=error.response)
        self.assertFalse(AIGateway()._is_retryable(exc))

    def test_background_submit_then_collect(self):
        posted = response(200, {"id": "resp-9", "status": "queued"})
        running = response(200, {"id": "resp-9", "status": "in_progress"})
        finished = response(200, {"id": "resp-9", "status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5},
                                  "output": [{"type": "web_search_call"}, {"type": "message", "content": [{"type": "output_text", "text": '{"a": 1}'}]}]})
        for item in (posted, running, finished):
            item.raise_for_status = Mock()
        with patch("apps.ai_engine.services.gateway.requests.post", return_value=posted), patch("apps.ai_engine.services.gateway.requests.get", side_effect=[running, finished]):
            gateway = AIGateway()
            started = gateway.submit_background("find competitors", response_schema={"type": "object"}, tools=[{"type": "web_search"}])
            self.assertIsNone(gateway.collect_background(started["request_id"], started["response_id"], response_schema={"type": "object"}))
            result = gateway.collect_background(started["request_id"], started["response_id"], response_schema={"type": "object"})
        self.assertEqual(result["structured_output"], {"a": 1})
        self.assertIsNone(result["estimated_cost_usd"])  # pricing not configured -> unknown, never zero


class PolicyCommandTests(TestCase):
    def test_creates_missing_policies_and_never_overwrites(self):
        from io import StringIO

        from django.core.management import call_command

        from apps.competitive_analysis.services.policies import require_provider_permission
        from apps.integrations.models import ProviderDataPolicy

        ProviderDataPolicy.objects.create(provider="serpapi", allow_query=True, allow_store_content=True, retention_days=7)
        call_command("ensure_market_data_policies", days=30, stdout=StringIO())
        policies = {p.provider: p for p in ProviderDataPolicy.objects.all()}
        self.assertEqual(set(policies), {"google_places", "outscraper", "website", "serpapi"})
        self.assertEqual(policies["serpapi"].retention_days, 7)  # existing policy untouched
        self.assertEqual(policies["outscraper"].retention_days, 30)
        with override_settings(APPERTIVO_INTERNAL_TOOL_MODE=False):
            for provider in ("google_places", "outscraper", "website", "serpapi"):
                require_provider_permission(provider, "allow_store_content")  # production checks now pass


class GeminiSchemaTests(SimpleTestCase):
    def test_openai_strict_key_is_dropped_for_gemini_but_enums_stay(self):
        from apps.ai_engine.services.gateway import _gemini_schema
        from apps.market_data.services.menu_tags import TAG_SCHEMA
        cleaned = _gemini_schema(TAG_SCHEMA)
        self.assertNotIn("additionalProperties", str(cleaned))
        self.assertIn("comfort_food", cleaned["properties"]["items"]["items"]["properties"]["tags"]["items"]["enum"])
        self.assertIn("additionalProperties", TAG_SCHEMA)  # the OpenAI schema is untouched
