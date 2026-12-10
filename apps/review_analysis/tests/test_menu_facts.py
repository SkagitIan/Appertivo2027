import json

from django.test import SimpleTestCase, TestCase

from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary
from apps.review_analysis.services import market
from apps.review_analysis.services.export import build_export
from apps.review_analysis.services.menu_facts import build_menu_facts, validate_menu_findings
from apps.review_analysis.tests.test_runner import make_venue


def row(name, **kw):
    base = {"name": name, "pattern": "recurring_market_pattern", "competitors_with": 4, "competitors_compared": 5, "subject_share": 0.0, "subject_items": 0,
            "competitor_median_share": 0.2, "subject_position": "not_observed_at_subject", "subject_median_price": None, "competitor_median_price": None,
            "price_position": "unknown", "venues_with_price": 0, "premium_vs_without_median": None, "venues_with_premium": 0}
    return {**base, **kw}


NUMBERS = {"subject_has_menu": True, "competitors_with_menu": 5, "price_coverage": {"competitors_with_prices": 5, "competitors_total": 5}, "overall_price": {"subject_median": "30.00", "competitor_median": "24.00"},
           "proteins": [{"name": "beef", "subject_items": 6, "subject_median_price": "30.00", "competitor_median_price": "20.00", "venues_with_price": 5},
                        {"name": "shrimp", "subject_items": 0, "subject_median_price": None, "competitor_median_price": "18.00", "venues_with_price": 4}],
           "ingredients": [row("shrimp"), row("sauce"), row("beef", subject_items=6, subject_share=0.4, competitor_median_share=0.1, subject_position="above_competitor_median"),
                           row("truffle", premium_vs_without_median=0.4, venues_with_premium=4, subject_items=1, subject_share=0.05),
                           row("shrimp", premium_vs_without_median=0.3, venues_with_premium=4, subject_items=0)],
           "categories": [row("herb_spice", subject_items=9, subject_median_price="38.00", competitor_median_price="20.00", price_position="above_competitor_median", venues_with_price=5),
                          row("seafood", subject_items=5, subject_median_price="38.00", competitor_median_price="28.00", price_position="above_competitor_median", venues_with_price=4)]}
REGIONAL = {"available": True, "identity": {"competitors_compared": 5, "subject_local_share": 0.1, "competitor_median_local_share": 0.3, "subject_local_share_sourced_only": 0.1,
                                            "competitor_median_sourced_only": 0.2, "subject_position": "below_competitor_median", "partly_inferred": True},
            "local_terms": [{"title": "Samish oysters", "section": "local_ingredient", "basis": "sourced", "gap": "competitors_list_it_you_do_not", "competitors_using": 3, "competitors_compared": 5, "subject_items": 0, "in_season_now": True, "seasonal_note": None, "months": [12]},
                            {"title": "Tulips", "section": "local_ingredient", "basis": "inferred", "gap": "nobody_lists_it", "competitors_using": 0, "competitors_compared": 5, "subject_items": 0, "in_season_now": False, "seasonal_note": None, "months": [4]}],
            "style_fit": {"tags": []}}


class MenuFactTests(SimpleTestCase):
    def facts(self):
        return build_menu_facts(NUMBERS, REGIONAL)

    def test_facts_are_selected_in_code_and_generic_words_skipped(self):
        facts = self.facts()
        kinds = [(f["kind"], f["label"]) for f in facts]
        self.assertIn(("ingredient_gap", "shrimp"), kinds)
        self.assertNotIn(("ingredient_gap", "sauce"), kinds)
        self.assertIn(("ingredient_strength", "beef"), kinds)
        self.assertIn(("price_overall", "overall food menu price"), kinds)
        self.assertEqual(next(f for f in facts if f["kind"] == "price_overall")["numbers"]["percent_vs_competitors"], 25.0)
        self.assertIn(("price_category", "seafood"), kinds)
        self.assertNotIn(("price_category", "herb_spice"), kinds)  # not a kind of dish
        self.assertIn(("price_protein", "beef"), kinds)
        self.assertEqual(next(f for f in facts if f["kind"] == "price_protein")["numbers"]["percent_vs_competitors"], 50.0)
        self.assertFalse([k for k in kinds if k[0] == "ingredient_premium"])
        self.assertEqual([f["fact_id"] for f in facts], [f"m{i}" for i in range(1, len(facts) + 1)])
        json.dumps(facts)

    def test_inferred_local_terms_are_flagged_and_never_observations(self):
        facts = {f["label"]: f for f in self.facts()}
        self.assertTrue(facts["Tulips"]["partly_inferred"] and not facts["Tulips"]["observable"])
        self.assertTrue(facts["local share of dishes"]["partly_inferred"])

    def test_findings_about_one_named_restaurant_are_not_openings(self):
        regional = {**REGIONAL, "local_terms": [{**REGIONAL["local_terms"][1], "title": "Rachawadee is a recommendation", "venues_named": ["Rachawadee Thai"]}]}
        labels = [f["label"] for f in build_menu_facts(NUMBERS, regional)]
        self.assertNotIn("Rachawadee is a recommendation", labels)

    def test_openings_must_be_local_ingredients_and_gaps_need_three_competitors(self):
        terms = [{**REGIONAL["local_terms"][1], "title": "Thai noodles", "section": "local_favorite", "venues_named": []},
                 {**REGIONAL["local_terms"][0], "title": "Local oysters", "competitors_using": 1}]
        labels = [f["label"] for f in build_menu_facts(NUMBERS, {**REGIONAL, "local_terms": terms})]
        self.assertNotIn("Thai noodles", labels)
        self.assertNotIn("Local oysters", labels)

    def test_no_menu_or_few_competitors_gives_no_menu_facts(self):
        self.assertEqual(build_menu_facts({**NUMBERS, "competitors_with_menu": 2}, {"available": False}), [])
        self.assertEqual(build_menu_facts({**NUMBERS, "subject_has_menu": False}, None), [])

    def test_validation_overwrites_numbers_and_limits_observations(self):
        facts = self.facts()
        gap = next(f for f in facts if f["kind"] == "ingredient_gap")
        strong = next(f for f in facts if f["kind"] == "ingredient_strength")
        out, rejected = validate_menu_findings([
            {"fact_id": gap["fact_id"], "topic": "t", "finding": "No shrimp on your menu.", "interpretation": "observation"},
            {"fact_id": strong["fact_id"], "topic": "t", "finding": "Beef heavy.", "interpretation": "observation"},
            {"fact_id": "m99", "topic": "t", "finding": "bad", "interpretation": "observation"},
            {"fact_id": strong["fact_id"], "topic": "t", "finding": "dup", "interpretation": "observation"}], facts)
        self.assertEqual(rejected, 2)
        self.assertEqual(out[0]["interpretation"], "hypothesis")  # a gap is never a plain observation
        self.assertEqual(out[1]["interpretation"], "observation")
        self.assertEqual(out[0]["numbers"], gap["numbers"])


class MarketReportMenuTests(TestCase):
    def test_report_saves_menu_context_and_findings_with_one_call(self):
        subject = make_venue("S", 3)
        rival = make_venue("R", 3)
        run = ReviewAnalysisRun.objects.create(subject=subject, status="running")
        run.competitors.add(rival)
        coverage = {"reviews_analyzed": 3, "sampled_or_capped": None}
        payload = {"dish_findings": [], "experience_findings": [], "explicit_requests": [], "occasions": [], "emerging_changes": [], "review_coverage": coverage}
        for v, role in ((subject, "subject"), (rival, "competitor")):
            VenueReviewSummary.objects.create(run=run, venue=v, role=role, reviews_analyzed=3, payload=payload)
        calls = []
        with __import__("unittest.mock").mock.patch.object(market, "_menu_context", return_value={"market": {}, "regional": {}, "facts": build_menu_facts(NUMBERS, REGIONAL)}):
            def fake(prompt):
                calls.append(json.loads(prompt))
                return {"market_findings": [], "subject_opportunities": [], "menu_findings": [{"fact_id": "m1", "topic": "x", "finding": "Shrimp gap.", "interpretation": "hypothesis"}]}
            report = market.build_market_report(run, extractor=fake)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["menu_facts"])
        self.assertEqual(report.payload["menu_findings"][0]["fact_id"], "m1")
        self.assertTrue(report.menu_context["facts"])
        self.assertTrue(build_export(run)["market_report"]["menu_context"]["facts"])


class RealMenuContextTests(TestCase):
    def test_context_from_real_menus_is_json_safe_and_yields_facts(self):
        from decimal import Decimal

        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.menu_analysis.models import Ingredient
        from apps.menu_analysis.services import resolve

        Ingredient.objects.create(name="shrimp", category="seafood")
        Ingredient.objects.create(name="beef", category="protein")
        subject = make_venue("S", 1)
        rivals = [make_venue(f"R{i}", 1) for i in range(3)]
        for venue, shrimp in [(subject, 0)] + [(r, 4) for r in rivals]:
            menu = ExtractedMenu.objects.create(venue=venue, input_hash=venue.name, status="complete")
            for i in range(4):
                MenuItem.objects.create(menu=menu, name=f"Beef {i}", description="beef", price_min=Decimal("30") if venue is subject else Decimal("20"))
            for i in range(shrimp):
                MenuItem.objects.create(menu=menu, name=f"Shrimp {i}", description="shrimp", price_min=Decimal("22"))
            resolve.resolve_venue_menu(venue)
        run = ReviewAnalysisRun.objects.create(subject=subject)
        run.competitors.add(*rivals)
        context = market._menu_context(run)
        json.dumps(context)
        self.assertNotIn("error", context)
        kinds = {f["kind"] for f in context["facts"]}
        self.assertIn("ingredient_gap", kinds)  # competitors list shrimp, the subject does not
        self.assertIn("price_overall", kinds)


class PriceCoverageTests(TestCase):
    """Menus without prices are normal for fine dining: price facts need enough priced venues and say how many."""

    def numbers(self, priced_venues, tier=None):
        return {"subject_has_menu": True, "competitors_with_menu": 5, "ingredients": [], "categories": [], "proteins": [],
                "overall_price": {"subject_median": "30.00", "competitor_median": "20.00"},
                "price_coverage": {"competitors_with_prices": priced_venues, "competitors_total": 5},
                "price_tier": tier or {"available": False}}

    def test_overall_price_needs_enough_priced_venues(self):
        self.assertEqual([f["kind"] for f in build_menu_facts(self.numbers(2), None)], [])
        facts = build_menu_facts(self.numbers(4), None)
        self.assertEqual(facts[0]["kind"], "price_overall")
        self.assertEqual(facts[0]["numbers"]["venues_with_price"], 4)

    def test_google_price_tier_fact_when_menus_have_no_prices(self):
        tier = {"available": True, "subject_level": 3, "competitor_median_level": 2.0, "competitors_with_tier": 4, "competitors_compared": 5, "position": "above_competitor_median"}
        facts = build_menu_facts(self.numbers(0, tier), None)
        self.assertEqual([f["kind"] for f in facts], ["price_tier"])
        self.assertTrue(facts[0]["observable"])


class GapSizeTests(TestCase):
    def test_tiny_ingredient_gap_is_not_a_fact(self):
        small = {"name": "egg", "subject_items": 0, "subject_share": 0.0, "competitors_with": 8, "competitors_compared": 11, "competitor_median_share": 0.02}
        big = {**small, "name": "clam", "competitor_median_share": 0.08}
        numbers = {"subject_has_menu": True, "competitors_with_menu": 11, "ingredients": [small, big], "categories": [], "proteins": [],
                   "overall_price": {"subject_median": None, "competitor_median": None}, "price_coverage": {}, "price_tier": {}}
        self.assertEqual([f["label"] for f in build_menu_facts(numbers, None)], ["clam"])
