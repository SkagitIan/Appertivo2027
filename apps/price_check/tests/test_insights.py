from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from apps.market_data.models import Venue
from apps.price_check.insights import neighborhood_snapshot
from apps.price_check.opportunity_analysis import clean
from apps.price_check.tests.test_owner import owner_with_venue


class InsightTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.subject = owner_with_venue()

    def test_ai_opportunities_merge_close_variants_before_display(self):
        context = {
            "index": {
                "I1": {"venue": 2}, "I2": {"venue": 3}, "I3": {"venue": 2}, "G1": {"venue": None},
            },
            "subject_pk": 1,
            "competitors": 2,
            "subject": self.subject,
        }
        answer = {
            "opportunities": [
                {"name": "Dungeness Crab", "kind": "regional_fit", "category": "First plates", "summary": "A regional opening.", "why_fit": "The area profile supports it.", "next_step": "Test one version.", "confidence": "high", "evidence_ids": ["I1", "G1"]},
                {"name": "Crab Cakes", "kind": "menu_gap", "category": "First plates", "summary": "A close variant.", "why_fit": "It is already nearby.", "next_step": "Compare portions.", "confidence": "medium", "evidence_ids": ["I2"]},
                {"name": "Fish Tacos", "kind": "menu_gap", "category": "Mains", "summary": "A different idea.", "why_fit": "It is on another local menu.", "next_step": "Draft a version.", "confidence": "medium", "evidence_ids": ["I3"]},
            ],
            "data_notes": [],
        }
        with patch("apps.price_check.opportunity_analysis.services.menu_api.menu_items", return_value=[{}, {}]):
            result = clean(answer, context)

        self.assertEqual([item["name"] for item in result["opportunities"]], ["Dungeness Crab", "Fish Tacos"])
        self.assertEqual(result["opportunities"][0]["menu_count"], 1)
        self.assertIn("repeated", result["notes"][0])

    def test_neighborhood_snapshot_ranks_saved_comparisons_and_builds_map_points(self):
        near = Venue.objects.create(google_place_id="near", name="Near", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
        far = Venue.objects.create(google_place_id="far", name="Far", latitude=Decimal("48.60"), longitude=Decimal("-122.33"))
        rows = [{"name": "Burger", "price": Decimal("12"), "median": Decimal("15"),
                 "peers": [{"venue": "Near", "price": Decimal("14")}, {"venue": "Far", "price": Decimal("20")}]},
                {"name": "Pasta", "price": Decimal("20"), "median": Decimal("20"),
                 "peers": [{"venue": "Near", "price": Decimal("18")}, {"venue": "Far", "price": Decimal("25")}] }]
        with patch("apps.price_check.owner.report", return_value={"rows": rows, "as_of_date": None}), \
                patch("apps.price_check.services.comparison", return_value={"competitors": [near, far]}):
            result = neighborhood_snapshot(self.restaurant)

        self.assertTrue(result["available"])
        self.assertEqual(result["rank"], 1)
        self.assertEqual(result["dishes"], 2)
        self.assertEqual({point["name"] for point in result["map_points"]}, {"Casa Uno", "Near", "Far"})
