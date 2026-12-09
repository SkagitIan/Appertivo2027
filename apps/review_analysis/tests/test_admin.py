from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.market_data.models import CompetitorEntry, CompetitorSet
from apps.review_analysis.models import ReviewAnalysisRun
from apps.review_analysis.services import dispatch
from apps.review_analysis.tests.test_runner import make_venue

URL = "admin:review_analysis_reviewanalysisrun_add"


class StartPageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="boss", password="x")
        self.subject = make_venue("Subject", 3)
        self.rival = make_venue("Rival", 2)
        cset = CompetitorSet.objects.create(subject=self.subject, status="resolved")
        CompetitorEntry.objects.create(competitor_set=cset, rank=1, ai_name="Rival", match_status="matched", venue=self.rival)
        self.client.force_login(self.admin)

    def post(self, **data):
        return self.client.post(reverse(URL), {"venue": self.subject.pk, **data})

    def test_page_is_staff_only(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse(URL)).status_code, 302)
        plain = get_user_model().objects.create_user(username="staff", password="x", is_staff=True)
        self.client.force_login(plain)
        self.assertEqual(self.client.get(reverse(URL)).status_code, 403)

    def test_page_lists_only_venues_with_review_text(self):
        make_venue("NoReviews", 0)
        page = self.client.get(reverse(URL)).content.decode()
        self.assertIn("Subject (3 reviews with text)", page)
        self.assertNotIn("NoReviews", page)

    def test_preview_shows_plan_and_leaves_nothing_behind(self):
        with patch.object(dispatch, "run_review_analysis") as run:
            page = self.post(preview="1").content.decode()
        self.assertIn("Planned AI calls: <strong>3</strong>", page)
        self.assertEqual(ReviewAnalysisRun.objects.count(), 0)
        run.assert_not_called()

    @override_settings(REVIEW_ANALYSIS_MAX_AI_CALLS=1)
    def test_over_limit_plan_hides_the_start_button(self):
        page = self.post(preview="1").content.decode()
        self.assertIn("Over the limit", page)
        self.assertNotIn('name="start"', page)

    def test_venue_without_competitors_cannot_start(self):
        lonely = make_venue("Lonely", 2)
        response = self.client.post(reverse(URL), {"venue": lonely.pk, "start": "1"})
        self.assertContains(response, "no matched competitors")
        self.assertEqual(ReviewAnalysisRun.objects.count(), 0)

    @override_settings(REVIEW_ANALYSIS_DISPATCH="queue")
    def test_start_creates_run_and_queues_a_job(self):
        with patch("apps.review_analysis.tasks.run_analysis_job.defer") as defer, self.captureOnCommitCallbacks(execute=True):
            response = self.post(start="1")
        run = ReviewAnalysisRun.objects.get()
        self.assertRedirects(response, reverse("admin:review_analysis_reviewanalysisrun_change", args=[run.pk]))
        defer.assert_called_once_with(run_id=str(run.pk))
        self.assertEqual(run.initiated_by, self.admin)
        self.assertEqual(run.competitors.count(), 1)


class ExecuteTests(TestCase):
    def setUp(self):
        self.run = ReviewAnalysisRun.objects.create(subject=make_venue("S", 1))

    def test_unexpected_error_is_recorded_on_the_run(self):
        with patch.object(dispatch, "run_review_analysis", side_effect=RuntimeError("boom")):
            run = dispatch.execute(self.run.pk)
        self.assertEqual(run.status, "failed")
        self.assertIn("boom", run.notes[-1])

    def test_a_run_that_already_started_is_not_run_twice(self):
        self.run.status = "running"
        self.run.save()
        with patch.object(dispatch, "run_review_analysis") as runner_call:
            dispatch.execute(self.run.pk)
        runner_call.assert_not_called()
