from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from apps.market_data.models import CompetitorChoice, Venue
from apps.price_check.insights import menu_opportunities, neighborhood_snapshot
from apps.price_check.tests.test_owner import menu_for, owner_with_venue


class InsightTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.subject = owner_with_venue()

    def test_menu_opportunities_groups_repeated_items_and_keeps_the_copy_honest(self):
        menu_for(self.subject, [("Burger", 12)])
        for index in (1, 2):
            rival = Venue.objects.create(google_place_id=f"r{index}", name=f"Rival {index}")
            menu_for(rival, [("Burger", 15), ("Chocolate Fudge Cake", 10)], origin="website")
            CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")

        result = menu_opportunities(self.restaurant)

        self.assertTrue(result["available"])
        cake = next(item for item in result["opportunities"] if item["name"] == "Chocolate Fudge Cake")
        self.assertEqual((cake["count"], cake["total"], cake["type"]), (2, 2, "Local favorite"))
        self.assertIn("not proof of demand", result["note"])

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
