import json
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.market_data.models import CompetitorEntry, CompetitorSet, ExtractedMenu, MenuItem, Venue, VenueReview
from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, ReviewExtraction
from apps.review_analysis.services import runner
from apps.review_analysis.services.budget import AICallBudgetExceeded, reserve_ai_call


def make_venue(name, reviews=0, texts=None):
    venue = Venue.objects.create(google_place_id=f"id-{name}", name=name)
    now = timezone.now()
    for i in range(reviews):
        VenueReview.objects.create(venue=venue, provider="outscraper", external_id=f"{name}-{i}", rating=4,
                                   text=(texts or ["The crab cakes were crisp."])[i % len(texts or [1])], published_at=now - timedelta(days=i + 1))
    return venue


def echo_extractor(prompt):
    data = json.loads(prompt)
    records = []
    for review in data["reviews"]:
        quote = "The crab cakes were crisp."
        signals = [{"topic": "dish", "target": "crab cakes", "normalized_target": "Crab Cakes", "sentiment": "positive", "stance": "praise",
                    "occasion": "not_stated", "evidence": quote}] if quote in review["text"] else []
        records.append({"schema_version": "1.0", "restaurant_id": data["restaurant_id"], "review_id": review["review_id"], "review_date": None, "rating": None, "signals": signals})
    return {"reviews": records}


def market_extractor(prompt):
    return {"market_findings": [], "subject_opportunities": []}


class RunnerTests(TestCase):
    def setUp(self):
        self.subject = make_venue("Subject", 3)
        self.rivals = [make_venue(f"Rival{i}", 3) for i in range(2)]
        menu = ExtractedMenu.objects.create(venue=self.subject, input_hash="h", status="complete")
        MenuItem.objects.create(menu=menu, name="Crab Cakes")

    def run_it(self, **kwargs):
        run = runner.create_run(self.subject, self.rivals)
        return runner.run_review_analysis(run, extractor=echo_extractor, market_extractor=market_extractor, **kwargs)

    def test_full_run_extracts_summarizes_and_reports(self):
        run = self.run_it()
        self.assertEqual(run.status, "complete")
        self.assertEqual(run.summaries.count(), 3)
        self.assertEqual(ReviewExtraction.objects.filter(run=run).count(), 9)
        self.assertTrue(MarketReport.objects.filter(run=run).exists())
        self.assertIsNotNone(run.period_start)

    def test_menu_names_come_from_latest_complete_menu(self):
        self.assertEqual(runner.menu_names(self.subject), ["Crab Cakes"])
        self.assertEqual(runner.menu_names(self.rivals[0]), [])

    def test_expired_reviews_are_not_analyzed(self):
        VenueReview.objects.filter(venue=self.subject).update(content_expires_at=timezone.now() - timedelta(days=1))
        run = self.run_it()
        self.assertEqual(run.status, "failed")
        self.assertFalse(ReviewExtraction.objects.filter(run=run, review__venue=self.subject).exists())

    def test_failed_competitor_is_recorded_as_gap_and_run_is_partial(self):
        def flaky(prompt):
            if f'"restaurant_id": "{self.rivals[0].pk}"' in prompt:
                raise RuntimeError("provider down")
            return echo_extractor(prompt)
        run = runner.create_run(self.subject, self.rivals)
        run = runner.run_review_analysis(run, extractor=flaky, market_extractor=market_extractor)
        self.assertEqual(run.status, "partial")
        self.assertTrue(any("Rival0" in note for note in run.notes))
        self.assertEqual(run.summaries.count(), 2)

    def test_market_report_needs_a_competitor_with_reviews(self):
        lone = runner.create_run(self.subject, [make_venue("Empty")])
        lone = runner.run_review_analysis(lone, extractor=echo_extractor, market_extractor=market_extractor)
        self.assertEqual(lone.status, "partial")
        self.assertFalse(MarketReport.objects.filter(run=lone).exists())

    def test_rerun_does_not_send_identical_reviews_again(self):
        self.run_it()
        calls = []
        second = runner.create_run(self.subject, self.rivals)
        runner.run_review_analysis(second, extractor=lambda p: calls.append(p) or echo_extractor(p), market_extractor=market_extractor)
        self.assertEqual(calls, [])
        self.assertEqual(ReviewExtraction.objects.filter(run=second).count(), 9)

    def test_plan_counts_calls_without_making_any(self):
        run = runner.create_run(self.subject, self.rivals)
        plan = runner.plan_run(run)
        self.assertEqual(plan["planned_ai_calls"], 3 + 1)
        self.assertEqual([v["needs_ai"] for v in plan["venues"]], [3, 3, 3])
        self.assertEqual(ReviewExtraction.objects.count(), 0)

    @override_settings(REVIEW_ANALYSIS_MAX_AI_CALLS=2)
    def test_run_that_exceeds_call_cap_is_refused_before_any_call(self):
        run = runner.create_run(self.subject, self.rivals)
        with self.assertRaises(AICallBudgetExceeded):
            runner.run_review_analysis(run)
        self.assertEqual(ReviewExtraction.objects.count(), 0)

    @override_settings(REVIEW_ANALYSIS_MAX_AI_CALLS=3)
    def test_call_counter_stops_at_cap(self):
        run = runner.create_run(self.subject, self.rivals)
        reserve_ai_call(run, 3)
        with self.assertRaises(AICallBudgetExceeded):
            reserve_ai_call(run)
        run.refresh_from_db()
        self.assertEqual(run.ai_calls, 3)

    def test_subject_is_never_its_own_competitor(self):
        run = runner.create_run(self.subject, [self.subject, *self.rivals])
        self.assertEqual(run.competitors.count(), 2)

    def test_competitors_from_latest_set_uses_matched_entries_only(self):
        competitor_set = CompetitorSet.objects.create(subject=self.subject, status="resolved")
        CompetitorEntry.objects.create(competitor_set=competitor_set, rank=1, ai_name="A", match_status="matched", venue=self.rivals[0])
        CompetitorEntry.objects.create(competitor_set=competitor_set, rank=2, ai_name="B", match_status="no_match")
        CompetitorEntry.objects.create(competitor_set=competitor_set, rank=3, ai_name="S", match_status="matched", venue=self.subject)
        self.assertEqual(runner.competitors_from_latest_set(self.subject), [self.rivals[0]])


class CommandTests(TestCase):
    def test_dry_run_prints_plan_and_leaves_no_run(self):
        subject = make_venue("Subject", 2)
        rival = make_venue("Rival", 2)
        out = StringIO()
        call_command("analyze_reviews", venue=subject.google_place_id, competitor=[rival.google_place_id], dry_run=True, stdout=out)
        self.assertEqual(json.loads(out.getvalue())["planned_ai_calls"], 3)
        self.assertEqual(ReviewAnalysisRun.objects.count(), 0)

    def test_unknown_venue_and_missing_competitors_are_errors(self):
        with self.assertRaises(CommandError):
            call_command("analyze_reviews", venue="nope", dry_run=True)
        subject = make_venue("Subject", 1)
        with self.assertRaises(CommandError):
            call_command("analyze_reviews", venue=subject.google_place_id, dry_run=True)
