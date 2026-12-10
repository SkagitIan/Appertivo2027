from django.test import TestCase

from apps.market_data.models import ExtractedMenu, MenuItem
from apps.menu_analysis.models import Ingredient
from apps.menu_analysis.services import resolve
from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary
from apps.review_analysis.services import runner
from apps.review_analysis.services.export import build_export
from apps.review_analysis.services.ingredients import build_ingredient_section
from apps.review_analysis.tests.test_runner import make_venue


def dish(name, ids, pos=1, neg=0):
    return {"dish": name, "review_ids": ids, "positive_count": pos, "negative_count": neg}


class IngredientSectionTests(TestCase):
    def setUp(self):
        crab = Ingredient.objects.create(name="crab", category="seafood")
        Ingredient.objects.create(name="dungeness crab", category="seafood", parent=crab)
        Ingredient.objects.create(name="steak", category="protein")
        self.subject = make_venue("Subject", 1)
        self.rivals = [make_venue(f"Rival {i}", 1) for i in range(3)]
        for venue in [self.subject, *self.rivals]:
            menu = ExtractedMenu.objects.create(venue=venue, input_hash=venue.name, status="complete")
            MenuItem.objects.create(menu=menu, name="Crab Louie", description="dungeness crab, lettuce")
            resolve.resolve_venue_menu(venue)
        self.run = ReviewAnalysisRun.objects.create(subject=self.subject, status="complete")
        self.run.competitors.add(*self.rivals)
        VenueReviewSummary.objects.create(run=self.run, venue=self.subject, role="subject", reviews_analyzed=10,
                                          payload={"dish_findings": [dish("Crab Louie", ["1", "2"]), dish("Mystery Thing", ["3"])]})
        for i, venue in enumerate(self.rivals):
            VenueReviewSummary.objects.create(run=self.run, venue=venue, role="competitor", reviews_analyzed=10,
                                              payload={"dish_findings": [dish("crab cakes", [f"r{i}a", f"r{i}b"], neg=1)]})

    def test_dish_findings_roll_up_to_ingredients_and_market_compares_rates(self):
        section = build_ingredient_section(self.run)
        row = next(r for r in section["ingredients"] if r["ingredient"] == "crab")
        self.assertEqual((row["pattern"], row["competitors_with"], row["competitors_compared"]), ("recurring_market_pattern", 3, 3))
        self.assertEqual((row["subject_rate"], row["competitor_median_rate"]), (0.2, 0.2))
        self.assertEqual(row["subject_position"], "in_line_with_competitor_median")
        self.assertEqual(row["subject_distinct_reviews"], 2)
        self.assertEqual(row["review_ids_by_restaurant"]["Subject"], ["1", "2"])
        self.assertEqual(row["competitor_max_rate"], 0.2)

    def test_linking_reports_menu_wording_and_unlinked(self):
        linking = build_ingredient_section(self.run)["dish_to_ingredient_linking"]
        self.assertEqual(linking["Subject"], {"menu": 1, "wording": 0, "none": 1})
        self.assertEqual(linking["Rival 0"], {"menu": 0, "wording": 1, "none": 0})

    def test_runner_step_and_export_include_the_section(self):
        MarketReport.objects.create(run=self.run, facts=[], payload={})
        runner._add_ingredient_section(self.run)
        data = build_export(self.run)
        self.assertTrue(data["market_report"]["ingredient_section"]["ingredients"])
