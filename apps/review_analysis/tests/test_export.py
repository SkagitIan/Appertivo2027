import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary
from apps.review_analysis.services.export import build_export
from apps.review_analysis.tests.test_runner import make_venue


class ExportTests(TestCase):
    def setUp(self):
        self.subject = make_venue("Max Dale's", 1)
        self.rival = make_venue("Rival", 1)
        self.run = ReviewAnalysisRun.objects.create(subject=self.subject, status="complete", ai_calls=3)
        self.run.competitors.add(self.rival)
        VenueReviewSummary.objects.create(run=self.run, venue=self.subject, role="subject", reviews_analyzed=1, payload={"dish_findings": []})
        MarketReport.objects.create(run=self.run, facts=[{"fact_id": "f1"}], payload={"market_findings": [], "subject_opportunities": [{"opportunity": "Test X", "pattern": "early_signal", "interpretation": "hypothesis"}]}, rejected_findings=1)
        self.admin = get_user_model().objects.create_superuser(username="boss", password="x")
        self.client.force_login(self.admin)
        self.url = reverse("admin:review_analysis_reviewanalysisrun_export", args=[self.run.pk])

    def test_export_has_run_summaries_facts_and_report(self):
        data = build_export(self.run)
        self.assertEqual(data["run"]["subject"]["name"], "Max Dale's")
        self.assertEqual([c["name"] for c in data["run"]["competitors"]], ["Rival"])
        self.assertEqual(data["venue_summaries"][0]["role"], "subject")
        self.assertEqual(data["market_report"]["facts"], [{"fact_id": "f1"}])
        self.assertEqual(data["market_report"]["rejected_findings"], 1)

    def test_run_without_a_report_still_exports(self):
        MarketReport.objects.all().delete()
        self.assertIsNone(build_export(self.run)["market_report"])

    def test_download_is_json_attachment(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment; filename=\"review-analysis-max-dales-", response["Content-Disposition"])
        self.assertEqual(json.loads(response.content)["run"]["id"], str(self.run.pk))

    def test_button_and_opportunities_appear_on_the_run_page(self):
        page = self.client.get(reverse("admin:review_analysis_reviewanalysisrun_change", args=[self.run.pk])).content.decode()
        self.assertIn(self.url, page)
        self.assertIn("Download JSON", page)
        self.assertIn("Test X", page)

    def test_access_is_limited_to_users_with_view_permission(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        plain = get_user_model().objects.create_user(username="staff", password="x", is_staff=True)
        self.client.force_login(plain)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_unknown_or_malformed_ids_are_404(self):
        base = self.url.rsplit(str(self.run.pk), 1)[0]
        self.assertEqual(self.client.get(base + "00000000-0000-0000-0000-000000000000/export/").status_code, 404)
        self.assertEqual(self.client.get(base + "not-a-uuid/export/").status_code, 404)
