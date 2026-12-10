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


class Fixture(TestCase):
    __test__ = False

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


class IngredientSectionTests(Fixture):
    __test__ = True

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


class RequestsAndLocalInterestTests(Fixture):
    __test__ = True

    def setUp(self):
        super().setUp()
        from apps.market_data.models import Region, RegionalFinding, RegionalProfile

        Ingredient.objects.create(name="oyster", category="seafood")
        Ingredient.objects.create(name="tulip syrup", category="sweet")
        for venue in [self.subject, *self.rivals]:
            venue.city, venue.region, venue.country_code = "La Conner", "WA", "US"
            venue.save()
        profile = RegionalProfile.objects.create(region=Region.objects.create(city="La Conner", region="WA", country_code="US"))
        RegionalFinding.objects.create(profile=profile, position=1, section="local_interest", title="Oysters", dishes=["oyster"], basis="sourced")
        for summary in VenueReviewSummary.objects.filter(run=self.run):
            summary.payload["explicit_requests"] = [{"request": "fresh oysters", "review_ids": ["q1"]}] if summary.venue == self.subject else []
            summary.payload["dish_findings"].append(dish("Oyster shooter", ["o1", "o2"]) if summary.venue != self.subject else dish("Oysters", ["o9"]))
            summary.save()

    def test_requested_ingredient_not_listed_by_any_competitor(self):
        row = next(r for r in build_ingredient_section(self.run)["requested_ingredients"] if r["ingredient"] == "oyster")
        self.assertEqual(row["distinct_reviews"], 1)
        self.assertEqual((row["competitors_listing_it"], row["competitors_with_menu"]), (0, 3))
        self.assertTrue(row["not_listed_by_any_competitor"])

    def test_local_interests_count_reviews_in_dishes_and_requests(self):
        row = build_ingredient_section(self.run)["local_interests"][0]
        self.assertEqual(row["title"], "Oysters")
        self.assertEqual(row["subject_distinct_reviews"], 2)  # dish review o9 plus request review q1
        self.assertEqual((row["competitors_with"], row["competitors_compared"]), (3, 3))
        self.assertEqual(row["competitor_median_rate"], 0.2)
        self.assertEqual(row["basis"], "sourced")


class RankingTests(Fixture):
    __test__ = True

    def test_ranked_by_difference_with_generic_words_last(self):
        Ingredient.objects.create(name="sauce", category="sauce")
        for summary in VenueReviewSummary.objects.filter(run=self.run):
            summary.payload["dish_findings"].append(dish("house sauce", ["z1", "z2", "z3"]))
            summary.save()
        rows = build_ingredient_section(self.run)["ingredients"]
        self.assertTrue(rows[-1]["generic"] and rows[-1]["ingredient"] == "sauce")
        self.assertIn("rate_difference", rows[0])
        diffs = [abs(r["rate_difference"] or 0) for r in rows if not r["generic"]]
        self.assertEqual(diffs, sorted(diffs, reverse=True))
