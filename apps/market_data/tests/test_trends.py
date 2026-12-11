from unittest.mock import MagicMock, patch

from django.test import TestCase

from apps.market_data.models import FoodTrendProfile
from apps.market_data.services import trends

PAYLOAD = {"summary": "Heat and comfort.", "trends": [
    {"label": "Hot honey", "kind": "flavor", "detail": "On fried chicken and pizza.", "why_it_works": "Cheap, craveable.", "match_terms": ["hot honey", "ab"],
     "momentum": "rising", "source_urls": ["https://example.com/a", "javascript:alert(1)"], "basis": "sourced"},
    {"label": "Mystery", "kind": "nonsense", "detail": "x", "why_it_works": "y", "match_terms": [], "momentum": "weird", "source_urls": [], "basis": "sourced"},
    {"label": "", "kind": "dish"},
]}


def gateway():
    g = MagicMock()
    g.submit_background.return_value = {"request_id": "r1", "response_id": "resp1"}
    g.collect_background.return_value = {"structured_output": PAYLOAD, "provider": "openai", "model": "m"}
    return g


class TrendsTests(TestCase):
    def test_clean_trend_validates(self):
        a, b = (trends.clean_trend(i) for i in PAYLOAD["trends"][:2])
        self.assertEqual(a["source_urls"], ["https://example.com/a"])
        self.assertEqual(a["match_terms"], ["hot honey"])
        self.assertEqual((b["kind"], b["momentum"], b["basis"]), ("dish", "steady", "inferred"))
        self.assertIsNone(trends.clean_trend(PAYLOAD["trends"][2]))

    def test_refresh_saves_once_and_reuses_while_fresh(self):
        g = gateway()
        first = trends.refresh(gateway=g, sleep=lambda s: None)
        self.assertEqual(len(first.findings), 2)
        again = trends.refresh(gateway=g, sleep=lambda s: None)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(g.submit_background.call_count, 1)
        self.assertEqual(FoodTrendProfile.objects.count(), 1)

    def test_force_makes_a_new_call_and_plan_is_free(self):
        g = gateway()
        self.assertEqual(trends.plan()["planned_ai_calls"], 1)
        trends.refresh(gateway=g, sleep=lambda s: None)
        self.assertEqual(trends.plan()["planned_ai_calls"], 0)
        trends.refresh(force=True, gateway=g, sleep=lambda s: None)
        self.assertEqual(g.submit_background.call_count, 2)

    def test_unusable_output_saves_nothing(self):
        g = gateway()
        g.collect_background.return_value = {"structured_output": {"summary": "", "trends": []}}
        with self.assertRaises(RuntimeError):
            trends.refresh(gateway=g, sleep=lambda s: None)
        self.assertEqual(FoodTrendProfile.objects.count(), 0)
