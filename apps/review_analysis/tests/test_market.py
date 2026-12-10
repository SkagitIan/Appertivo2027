import copy

from django.test import TestCase, override_settings

from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary
from apps.review_analysis.services import market as rm
from apps.market_data.models import Venue


def summary_payload(analyzed, *, experience=(), dishes=(), requests=(), sampled=False):
    return {
        "schema_version": "1.0", "restaurant_id": "x", "role": "x", "period_start": None, "period_end": None,
        "review_coverage": {"reviews_available": None, "reviews_in_window": analyzed, "reviews_analyzed": analyzed, "reviews_with_signals": analyzed,
                            "sampled_or_capped": True if sampled else None, "collection_limit_reached": sampled, "note": ""},
        "dish_findings": [{"dish": n, "on_menu": True, "mention_count": len(ids), "mention_rate": round(len(ids) / analyzed, 4), "positive_count": len(ids),
                           "negative_count": 0, "request_count": 0, "review_ids": ids, "evidence": ["q-" + n]} for n, ids in dishes],
        "experience_findings": [{"topic": t, "stance": s, "mention_count": len(ids), "mention_rate": round(len(ids) / analyzed, 4), "review_ids": ids, "evidence": [f"{t} quote"]} for t, s, ids in experience],
        "occasions": [], "emerging_changes": [],
        "explicit_requests": [{"request": n, "topic": "request", "mention_count": len(ids), "mention_rate": round(len(ids) / analyzed, 4), "review_ids": ids, "evidence": ["ask"]} for n, ids in requests],
    }


class MarketTestCase(TestCase):
    def setUp(self):
        self.subject = self.restaurant("Subject")
        self.run = ReviewAnalysisRun.objects.create(subject=self.subject)
        self.next_id = 0

    def restaurant(self, name):
        return Venue.objects.create(google_place_id=f"place-{name}-{Venue.objects.count()}", name=name)

    def ids(self, count):
        out = [str(self.next_id + i) for i in range(count)]
        self.next_id += count
        return out

    def add(self, restaurant, analyzed, role="competitor", **kwargs):
        return VenueReviewSummary.objects.create(run=self.run, venue=restaurant, role=role, reviews_analyzed=analyzed, payload=summary_payload(analyzed, **kwargs))

    def competitors(self, count, with_wait=0, analyzed=10, **kwargs):
        rows = []
        for i in range(count):
            wait = [("wait", "complaint", self.ids(2))] if i < with_wait else []
            rows.append(self.add(self.restaurant(f"C{i}"), analyzed, experience=wait, **kwargs))
        return rows


class FactTests(MarketTestCase):
    def wait_fact(self):
        facts, _ = rm.compute_market_facts(self.run)
        return next(f for f in facts if f["name"] == "wait:complaint")

    def test_pattern_labels_follow_restaurant_counts(self):
        self.add(self.subject, 10, role="subject")
        self.competitors(6, with_wait=3)
        self.assertEqual(self.wait_fact()["pattern"], "recurring_market_pattern")
        VenueReviewSummary.objects.filter(run=self.run).exclude(venue=self.subject).delete()
        self.competitors(5, with_wait=2)
        self.assertEqual(self.wait_fact()["pattern"], "early_signal")
        VenueReviewSummary.objects.filter(run=self.run).exclude(venue=self.subject).delete()
        self.competitors(5, with_wait=1)
        with override_settings(REVIEW_MARKET_MIN_REVIEWS=2):
            self.assertEqual(self.wait_fact()["pattern"], "single_restaurant")

    def test_threshold_is_configurable(self):
        self.add(self.subject, 10, role="subject")
        self.competitors(5, with_wait=2)
        with override_settings(REVIEW_RECURRING_MIN_RESTAURANTS=2):
            self.assertEqual(self.wait_fact()["pattern"], "recurring_market_pattern")

    def test_big_restaurant_does_not_dominate_median(self):
        self.add(self.subject, 10, role="subject", experience=[("wait", "complaint", self.ids(1))])
        for analyzed, count in ((200, 100), (10, 1), (10, 1), (10, 1)):
            self.add(self.restaurant(f"C{analyzed}-{count}-{self.next_id}"), analyzed, experience=[("wait", "complaint", self.ids(count))])
        fact = self.wait_fact()
        self.assertEqual(fact["competitor_median_rate"], 0.1)
        self.assertEqual((fact["competitor_min_rate"], fact["competitor_max_rate"]), (0.1, 0.5))
        self.assertEqual(fact["subject_position"], "at_competitor_median")

    def test_restaurants_without_the_signal_count_as_zero_in_median(self):
        self.add(self.subject, 10, role="subject")
        self.competitors(5, with_wait=2)
        fact = self.wait_fact()
        self.assertEqual(fact["competitor_median_rate"], 0.0)
        self.assertEqual((fact["competitors_supporting"], fact["competitors_compared"]), (2, 5))
        self.assertEqual(fact["subject_position"], "not_observed_at_subject")

    def test_competitor_with_no_analyzed_reviews_is_excluded(self):
        self.add(self.subject, 10, role="subject")
        self.competitors(2, with_wait=2)
        self.add(self.restaurant("Empty"), 0)
        _, coverage = rm.compute_market_facts(self.run)
        self.assertEqual(len(coverage), 3)

    def test_sampled_restaurants_are_carried_into_facts(self):
        self.add(self.subject, 10, role="subject")
        sampled = self.competitors(1, with_wait=1, sampled=True)[0]
        self.competitors(1, with_wait=1)
        self.assertEqual(self.wait_fact()["sampled_restaurants"], [str(sampled.venue_id)])

    def test_single_review_signals_are_ignored(self):
        self.add(self.subject, 10, role="subject")
        self.add(self.restaurant("C"), 10, dishes=[("Crab Cakes", self.ids(1))])
        facts, _ = rm.compute_market_facts(self.run)
        self.assertEqual(facts, [])

    def test_needs_subject_and_a_competitor(self):
        with self.assertRaises(rm.MarketReportError):
            rm.compute_market_facts(self.run)
        self.add(self.subject, 10, role="subject")
        with self.assertRaises(rm.MarketReportError):
            rm.compute_market_facts(self.run)

    def test_requests_and_dishes_become_facts(self):
        self.add(self.subject, 10, role="subject", dishes=[("Crab Cakes", self.ids(2))])
        self.add(self.restaurant("C"), 10, dishes=[("Crab Cakes", self.ids(3))], requests=[("Vegan Menu", self.ids(2))])
        kinds = {(f["kind"], f["label"]) for f in rm.compute_market_facts(self.run)[0]}
        self.assertEqual(kinds, {("dish", "Crab Cakes"), ("request", "Vegan Menu")})


@override_settings(REVIEW_MARKET_MAX_FACTS=10)
class SelectionTests(MarketTestCase):
    def test_dishes_requests_and_subject_signals_are_not_crowded_out(self):
        topics = ["service", "wait", "value", "atmosphere", "cleanliness", "drinks", "portion", "dietary"]
        everyone = [(t, "praise", self.ids(2)) for t in topics] + [(t, "complaint", self.ids(2)) for t in topics]
        self.add(self.subject, 20, role="subject", experience=everyone[:3], dishes=[("Prime Rib", self.ids(2))])
        for _ in range(5):
            self.add(self.restaurant(f"C{self.next_id}"), 20, experience=everyone)
        self.add(self.restaurant("Ask"), 20, requests=[("Vegan Menu", self.ids(2))], dishes=[("Calamari", self.ids(2))])
        facts, _ = rm.compute_market_facts(self.run)
        kinds = {(f["kind"], f["label"]) for f in facts}
        self.assertEqual(len(facts), 10)
        self.assertIn(("dish", "Prime Rib"), kinds)
        self.assertIn(("request", "Vegan Menu"), kinds)
        self.assertIn(("dish", "Calamari"), kinds)

    def test_leftover_slots_are_filled_most_common_first(self):
        self.add(self.subject, 20, role="subject")
        for _ in range(3):
            self.add(self.restaurant(f"C{self.next_id}"), 20, experience=[(t, "praise", self.ids(2)) for t in ("service", "wait", "value", "drinks")])
        facts, _ = rm.compute_market_facts(self.run)
        self.assertEqual(len(facts), 4)

    def test_cap_is_respected_and_ids_are_sequential(self):
        self.add(self.subject, 20, role="subject")
        for _ in range(3):
            self.add(self.restaurant(f"C{self.next_id}"), 20, experience=[(t, s, self.ids(2)) for t in ("service", "wait", "value", "drinks", "portion", "dietary") for s in ("praise", "complaint")])
        facts, _ = rm.compute_market_facts(self.run)
        self.assertEqual([f["fact_id"] for f in facts], [f"f{i}" for i in range(1, 11)])


class ValidationTests(MarketTestCase):
    def setUp(self):
        super().setUp()
        self.subject_ids = self.ids(2)
        self.add(self.subject, 10, role="subject", experience=[("wait", "complaint", self.subject_ids)])
        self.competitors(4, with_wait=3)
        self.facts, self.coverage = rm.compute_market_facts(self.run)
        self.fact = next(f for f in self.facts if f["name"] == "wait:complaint")
        self.rid = next(iter(self.fact["review_ids_by_restaurant"].values()))[0]

    def finding(self, **overrides):
        base = {"fact_id": self.fact["fact_id"], "finding_type": "common_frustration", "topic": "wait", "finding": "Guests complain about waits.",
                "restaurants_supporting": ["999"], "distinct_review_count": 99, "subject_status": "shared_issue",
                "evidence_review_ids": [self.rid, "424242"], "counterevidence_restaurants": []}
        base.update(overrides)
        return base

    def validate(self, findings=(), opportunities=()):
        return rm.validate_market_output({"market_findings": list(findings), "subject_opportunities": list(opportunities)}, self.facts)

    def test_code_numbers_replace_model_numbers_and_bad_ids_are_dropped(self):
        findings, _, rejected, _ = self.validate([self.finding()])
        item = findings[0]
        self.assertEqual(item["evidence_review_ids"], [self.rid])
        self.assertEqual(item["distinct_review_count"], 6 + 2)
        self.assertEqual(item["restaurants_supporting"], self.fact["restaurants_supporting"])
        self.assertEqual((item["pattern"], rejected), ("recurring_market_pattern", 0))

    def test_unknown_fact_or_no_valid_evidence_is_rejected(self):
        findings, _, rejected, _ = self.validate([self.finding(fact_id="f999"), self.finding(evidence_review_ids=["424242"])])
        self.assertEqual((findings, rejected), ([], 2))

    def test_invalid_enum_rejected(self):
        findings, _, rejected, _ = self.validate([self.finding(finding_type="great_vibes")])
        self.assertEqual((findings, rejected), ([], 1))

    def test_common_label_is_downgraded_below_threshold(self):
        self.fact["pattern"], self.fact["competitors_supporting"] = "single_restaurant", 1
        findings, _, _, adjusted = self.validate([self.finding()])
        self.assertEqual((findings[0]["finding_type"], adjusted), ("differentiator", 1))
        self.fact["pattern"] = "early_signal"
        findings, _, _, adjusted = self.validate([self.finding()])
        self.assertEqual((findings[0]["finding_type"], findings[0]["pattern"], adjusted), ("common_frustration", "early_signal", 1))

    def test_opportunity_needs_competitor_evidence_and_is_hypothesis_unless_recurring(self):
        good = {"fact_id": self.fact["fact_id"], "opportunity": "Test faster seating.", "basis": "cross_market_frustration", "supporting_restaurants": ["nope"],
                "subject_evidence_review_ids": self.subject_ids + ["777"], "competitor_evidence_review_ids": [self.rid], "interpretation": "observation"}
        bad = dict(good, competitor_evidence_review_ids=["777"])
        _, opportunities, rejected, _ = self.validate(opportunities=[good, bad])
        self.assertEqual((len(opportunities), rejected), (1, 1))
        self.assertEqual(opportunities[0]["subject_evidence_review_ids"], sorted(self.subject_ids))
        self.assertEqual(opportunities[0]["interpretation"], "observation")
        self.fact["pattern"] = "early_signal"
        _, opportunities, _, adjusted = self.validate(opportunities=[good])
        self.assertEqual((opportunities[0]["interpretation"], adjusted), ("hypothesis", 1))

    def test_malformed_response_raises(self):
        with self.assertRaises(rm.MarketReportError):
            rm.validate_market_output({"market_findings": []}, self.facts)


class BuildReportTests(MarketTestCase):
    def test_schema_is_closed_and_fully_required(self):
        def walk(node):
            if isinstance(node, dict):
                if "properties" in node:
                    self.assertIs(node["additionalProperties"], False)
                    self.assertEqual(sorted(node["required"]), sorted(node["properties"]))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(rm.MARKET_SCHEMA)

    def test_build_saves_validated_report_and_replaces_on_rerun(self):
        self.add(self.subject, 10, role="subject")
        self.competitors(4, with_wait=3)
        prompts = []

        def extractor(prompt):
            prompts.append(prompt)
            import json
            fact = json.loads(prompt)["facts"][0]
            return {"market_findings": [{"fact_id": fact["fact_id"], "finding_type": "common_frustration", "topic": "wait", "finding": "Waits recur.",
                                         "restaurants_supporting": [], "distinct_review_count": 0, "subject_status": "not_observed",
                                         "evidence_review_ids": list(next(iter(fact["competitor_review_ids"].values()))), "counterevidence_restaurants": []}],
                    "subject_opportunities": []}

        report = rm.build_market_report(self.run, extractor=extractor)
        rm.build_market_report(self.run, extractor=extractor)
        self.assertEqual(MarketReport.objects.filter(run=self.run).count(), 1)
        self.assertEqual(report.payload["competitor_count"], 4)
        self.assertEqual(report.payload["market_findings"][0]["pattern"], "recurring_market_pattern")
        self.assertNotIn("review_ids_by_restaurant", prompts[0])
        self.assertEqual(len(prompts), 2)

    def test_no_facts_means_no_model_call(self):
        self.add(self.subject, 10, role="subject")
        self.competitors(2)

        def fail(prompt):
            raise AssertionError("model should not be called")

        report = rm.build_market_report(self.run, extractor=fail)
        self.assertEqual(report.payload["market_findings"], [])
