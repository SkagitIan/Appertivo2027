import copy
import json
from pathlib import Path

from django.test import SimpleTestCase

from apps.review_analysis.services.quality import check_export

FIXTURES = Path(__file__).parent / "fixtures"


def export(menu_facts=(), menu_findings=(), market_findings=(), opportunities=(), coverage=None):
    return {"run": {"status": "complete", "notes": []}, "market_report": {
        "facts": [{"fact_id": "f1"}],
        "menu_context": {"facts": list(menu_facts), "market": {"price_coverage": {"subject_priced_items": 10}}},
        "report": {"market_findings": list(market_findings), "menu_findings": list(menu_findings), "subject_opportunities": list(opportunities), "coverage": coverage or {}}}}


def rules(violations, severity=None):
    return {v["rule"] for v in violations if severity in (None, v["severity"])}


def fact(**numbers):
    return {"fact_id": "m1", "kind": "price_category", "label": "protein", "observable": True, "numbers": {"venues_with_price": 5, "percent_vs_competitors": 20.0, **numbers}}


def finding(text, numbers, **extra):
    return {"fact_id": "m1", "topic": "t", "finding": text, "numbers": numbers, "interpretation": "observation", **extra}


class QualityCheckTests(SimpleTestCase):
    def test_clean_export_has_no_violations(self):
        f = fact()
        self.assertEqual(check_export(export([f], [finding("Prices run 20% above 5 venues.", f["numbers"])])), [])

    def test_saved_export_from_before_the_fixes_is_caught(self):
        data = json.loads((FIXTURES / "before_price_and_gap_fixes.json").read_text())
        found = check_export(data)
        self.assertIn("gap_is_not_trivial", rules(found, "error"))
        self.assertIn("price_facts_agree", rules(found, "warn"))

    def test_unknown_fact_and_changed_numbers_are_errors(self):
        f = fact()
        bad = check_export(export([f], [finding("x", {"venues_with_price": 5, "percent_vs_competitors": 99}), {**finding("y", f["numbers"]), "fact_id": "zz"}]))
        self.assertTrue({"numbers_come_from_fact", "finding_cites_fact"} <= rules(bad, "error"))

    def test_text_with_number_not_in_fact_is_an_error(self):
        f = fact()
        self.assertIn("text_numbers_match_fact", rules(check_export(export([f], [finding("Prices are 47% higher.", f["numbers"])])), "error"))

    def test_raw_ratio_and_sales_claims(self):
        f = fact()
        found = check_export(export([f], [finding("Share is 0.2927 and will lift sales.", f["numbers"])]))
        self.assertIn("no_raw_ratios", rules(found, "warn"))
        self.assertIn("no_unsupported_claims", rules(found, "error"))

    def test_price_fact_needs_enough_priced_venues(self):
        self.assertIn("price_needs_enough_venues", rules(check_export(export([fact(venues_with_price=2)])), "error"))

    def test_observation_of_a_hypothesis_fact_is_an_error(self):
        f = {**fact(), "observable": False}
        self.assertIn("unobservable_is_hypothesis", rules(check_export(export([f], [finding("20%", f["numbers"])])), "error"))

    def test_contradicting_price_facts_warn(self):
        facts = [{**fact(percent_vs_competitors=-15.0), "fact_id": "m1", "kind": "price_overall"}, {**fact(percent_vs_competitors=30.0), "fact_id": "m2"}, {**fact(percent_vs_competitors=40.0), "fact_id": "m3", "kind": "price_protein"}]
        self.assertIn("price_facts_agree", rules(check_export(export(facts)), "warn"))

    def test_market_finding_position_must_match_rates(self):
        bad = {"topic": "x", "fact_id": "f1", "finding": "ok", "evidence_review_ids": ["1"], "subject_rate": 0.2, "competitor_median_rate": 0.5,
               "competitor_min_rate": 0.1, "competitor_max_rate": 0.9, "subject_position": "above_competitor_median"}
        self.assertIn("position_matches_rates", rules(check_export(export(market_findings=[bad])), "error"))

    def test_opportunity_needs_evidence_for_its_basis(self):
        subject_based = {"basis": "cross_market_frustration", "opportunity": "t", "interpretation": "hypothesis", "subject_evidence_review_ids": [], "competitor_evidence_review_ids": ["1"]}
        competitor_based = {"basis": "competitor_signature", "opportunity": "t", "interpretation": "hypothesis", "subject_evidence_review_ids": [], "competitor_evidence_review_ids": ["1"]}
        self.assertEqual(rules(check_export(export(opportunities=[subject_based])), "error"), {"opportunity_has_evidence"})
        self.assertEqual(check_export(export(opportunities=[competitor_based])), [])

    def test_failed_run_is_an_error(self):
        data = copy.deepcopy(export())
        data["run"]["status"] = "failed"
        self.assertIn("run_complete", rules(check_export(data), "error"))
