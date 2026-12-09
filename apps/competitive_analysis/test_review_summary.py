from datetime import date, datetime, timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.competitive_analysis.models import ReviewAcquisition, ReviewExtraction, ReviewSignal
from apps.competitive_analysis.services.review_summary import build_restaurant_summary
from apps.competitive_analysis.models import AnalysisRun
from apps.competitive_analysis.test_review_signals import ExtractionTestCase
from apps.restaurants.models import Restaurant, Review


class SummaryTestCase(ExtractionTestCase):
    def setUp(self):
        super().setUp()
        self.run.review_start = date(2026, 9, 10)
        self.run.review_end = date(2026, 12, 9)
        self.run.save()
        self.count = 0

    def add_review(self, day, signals=(), text="text"):
        self.count += 1
        when = timezone.make_aware(datetime(2026, 9, 10) + timedelta(days=day))
        review = Review.objects.create(restaurant=self.restaurant, provider="outscraper", external_id=f"x{self.count}", text=text, published_at=when)
        ReviewExtraction.objects.create(run=self.run, review=review, schema_version="1.0", prompt_version="v", input_hash="h", signal_count=len(signals))
        for item in signals:
            fields = {"topic": "dish", "target": "", "normalized_target": "", "sentiment": "positive", "stance": "praise", "occasion": "not_stated", "evidence": "q"}
            fields.update(item)
            ReviewSignal.objects.create(run=self.run, review=review, **fields)
        return review

    def summarize(self, **kwargs):
        return build_restaurant_summary(self.run, self.restaurant, role="subject", **kwargs).payload


class AggregateTests(SummaryTestCase):
    def setUp(self):
        super().setUp()
        Review.objects.all().delete()
        ReviewExtraction.objects.all().delete()

    def test_counts_are_distinct_reviews_not_signals(self):
        crab = {"normalized_target": "Crab Cakes", "target": "crab cakes"}
        self.add_review(5, [dict(crab, evidence="a"), dict(crab, evidence="b", sentiment="negative", stance="complaint")])
        self.add_review(6, [dict(crab, evidence="c")])
        self.add_review(7)
        payload = self.summarize()
        dish = payload["dish_findings"][0]
        self.assertEqual((dish["dish"], dish["mention_count"], dish["positive_count"], dish["negative_count"]), ("Crab Cakes", 2, 2, 1))
        self.assertTrue(dish["on_menu"])
        self.assertEqual(dish["mention_rate"], round(2 / 3, 4))
        self.assertEqual(len(dish["review_ids"]), 2)
        self.assertEqual(dish["evidence"], ["a", "b", "c"])

    def test_dish_not_on_menu_is_labelled_and_other_topics_are_not_dishes(self):
        self.add_review(5, [{"target": "lobster roll"}, {"topic": "service", "target": "waiter"}])
        payload = self.summarize()
        self.assertEqual([(d["dish"], d["on_menu"]) for d in payload["dish_findings"]], [("Lobster Roll", False)])

    def test_experience_findings_group_by_topic_and_stance(self):
        complaint = {"topic": "wait", "stance": "complaint", "sentiment": "negative"}
        self.add_review(5, [complaint, complaint])
        self.add_review(6, [complaint])
        self.add_review(7, [{"topic": "wait", "stance": "praise"}])
        findings = {(f["topic"], f["stance"]): f["mention_count"] for f in self.summarize()["experience_findings"]}
        self.assertEqual(findings, {("wait", "complaint"): 2, ("wait", "praise"): 1})

    def test_requests_are_separate_from_experience_findings(self):
        request = {"topic": "request", "stance": "request", "sentiment": "neutral", "target": "Gluten Free Pasta"}
        self.add_review(5, [request])
        self.add_review(6, [dict(request, target="gluten free pasta")])
        payload = self.summarize()
        self.assertEqual([(r["mention_count"]) for r in payload["explicit_requests"]], [2])
        self.assertEqual(payload["experience_findings"], [])

    def test_occasions_exclude_not_stated(self):
        self.add_review(5, [{"occasion": "date_night"}, {"topic": "service", "occasion": "date_night"}])
        self.add_review(6, [{"topic": "service"}])
        occasions = self.summarize()["occasions"]
        self.assertEqual([(o["occasion"], o["mention_count"]) for o in occasions], [("date_night", 1)])

    def test_empty_run_returns_empty_arrays_and_null_unknowns(self):
        payload = self.summarize()
        for key in ("dish_findings", "experience_findings", "occasions", "explicit_requests", "emerging_changes"):
            self.assertEqual(payload[key], [])
        self.assertEqual(payload["review_coverage"]["reviews_analyzed"], 0)
        self.assertIsNone(payload["review_coverage"]["reviews_available"])
        self.assertIsNone(payload["review_coverage"]["sampled_or_capped"])

    def test_other_restaurants_and_runs_are_not_mixed_in(self):
        self.add_review(5, [{"normalized_target": "Crab Cakes"}])
        other = Restaurant.objects.create(organization=self.restaurant.organization, name="Other", created_by=self.restaurant.created_by)
        review = Review.objects.create(restaurant=other, provider="outscraper", external_id="o1", text="t", published_at=timezone.now())
        ReviewExtraction.objects.create(run=self.run, review=review, schema_version="1.0", prompt_version="v", input_hash="h")
        ReviewSignal.objects.create(run=self.run, review=review, topic="dish", target="x", normalized_target="Crab Cakes", sentiment="positive", stance="praise", evidence="q")
        other_run = AnalysisRun.objects.create(research_job=self.run.research_job, subject=self.restaurant)
        mine = Review.objects.get(restaurant=self.restaurant)
        ReviewSignal.objects.create(run=other_run, review=mine, topic="dish", target="x", normalized_target="Crab Cakes", sentiment="positive", stance="praise", evidence="q")
        payload = self.summarize()
        self.assertEqual(payload["dish_findings"][0]["mention_count"], 1)
        self.assertEqual(payload["review_coverage"]["reviews_analyzed"], 1)

    def test_summary_is_replaced_not_duplicated_on_rerun(self):
        self.add_review(5, [{"normalized_target": "Crab Cakes"}])
        self.summarize()
        self.add_review(6, [{"normalized_target": "Crab Cakes"}])
        self.summarize()
        self.assertEqual(self.run.review_summaries.count(), 1)
        self.assertEqual(self.run.review_summaries.get().payload["dish_findings"][0]["mention_count"], 2)


class CoverageTests(SummaryTestCase):
    def setUp(self):
        super().setUp()
        Review.objects.all().delete()
        ReviewExtraction.objects.all().delete()

    def test_known_available_total_marks_sample(self):
        self.add_review(5)
        coverage = self.summarize(reviews_available=84)["review_coverage"]
        self.assertEqual((coverage["reviews_available"], coverage["reviews_analyzed"], coverage["sampled_or_capped"]), (84, 1, True))

    def test_hitting_collection_limit_is_reported_when_total_unknown(self):
        self.add_review(5)
        ReviewAcquisition.objects.create(restaurant=self.restaurant, requested_start=date(2026, 9, 10), requested_end=date(2026, 12, 9), reviews_retrieved=100, collection_limit=100)
        coverage = self.summarize()["review_coverage"]
        self.assertTrue(coverage["collection_limit_reached"])
        self.assertTrue(coverage["sampled_or_capped"])

    def test_reviews_with_signals_counted(self):
        self.add_review(5, [{"topic": "service"}])
        self.add_review(6)
        coverage = self.summarize()["review_coverage"]
        self.assertEqual((coverage["reviews_analyzed"], coverage["reviews_with_signals"]), (2, 1))


@override_settings(REVIEW_CHANGE_MIN_REVIEWS_PER_HALF=4, REVIEW_CHANGE_MIN_RATE_SHIFT=0.10, REVIEW_CHANGE_MIN_MENTIONS=3)
class EmergingChangeTests(SummaryTestCase):
    def setUp(self):
        super().setUp()
        Review.objects.all().delete()
        ReviewExtraction.objects.all().delete()

    def fill(self, early_waits, late_waits, per_half=5):
        wait = [{"topic": "wait", "stance": "complaint", "sentiment": "negative"}]
        for i in range(per_half):
            self.add_review(5 + i, wait if i < early_waits else [])
        for i in range(per_half):
            self.add_review(60 + i, wait if i < late_waits else [])

    def test_rising_complaint_is_flagged_with_rates(self):
        self.fill(early_waits=0, late_waits=4)
        change = self.summarize()["emerging_changes"][0]
        self.assertEqual((change["kind"], change["name"], change["direction"]), ("experience", "wait:complaint", "rising"))
        self.assertEqual((change["earlier_rate"], change["later_rate"]), (0.0, 0.8))

    def test_small_shift_or_few_mentions_not_flagged(self):
        self.fill(early_waits=2, late_waits=2)
        self.assertEqual(self.summarize()["emerging_changes"], [])

    def test_too_few_reviews_in_a_half_means_no_changes(self):
        self.fill(early_waits=0, late_waits=3, per_half=3)
        self.assertEqual(self.summarize()["emerging_changes"], [])
