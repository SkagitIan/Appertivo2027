from django.test import TestCase, override_settings
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, AcquisitionTask, Venue
from apps.workspace import sample_report
from apps.workspace.tests import make_owner


class AnonymizeTests(TestCase):
    def test_names_are_replaced_in_text_and_attributes_and_only_text_is_blurred(self):
        html = '<h1 title="Ruth\'s Chris">Ruth’s Chris Steak House beats Stevie\'s</h1><p>See stevies.example</p>'
        reps = [(f, "Competitor A") for f in sample_report._variants("Ruth's Chris Steak House")] + [("Stevie's", "Your restaurant")]
        out = sample_report.anonymize(html, reps, {"stevies.example"})
        self.assertNotIn("Ruth", out)
        self.assertNotIn("Stevie", out)
        self.assertNotIn("stevies.example", out)
        self.assertIn('title="Competitor A"', out)
        self.assertIn('<span class="sample-blur">Competitor A</span>', out)
        self.assertNotIn('title="<span', out)

    def test_short_forms_are_hidden_too(self):
        out = sample_report.anonymize("<p>The Capital Grille opened. Capital wins.</p>", [(f, "Competitor B") for f in sample_report._variants("The Capital Grille")], set())
        self.assertNotIn("Capital Grille", out)


class SampleReportViewTests(TestCase):
    def test_404_until_a_run_is_chosen(self):
        self.assertEqual(self.client.get("/sample-report/").status_code, 404)

    def test_old_demo_link_goes_home_when_off(self):
        self.assertRedirects(self.client.get("/tools/restaurant-competitive-analysis/"), "/", fetch_redirect_response=False)

    def test_published_sample_hides_real_names(self):
        user, restaurant = make_owner("a@example.com", "Casa Secreta")
        subject = Venue.objects.create(google_place_id="s1", name="Casa Secreta", city="Mount Vernon", website="https://casasecreta.example")
        rival = Venue.objects.create(google_place_id="r1", name="Luigi's Trattoria", city="Mount Vernon", website="https://luigis.example")
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject,
                                            status=AcquisitionRun.Status.COMPLETE, finished_at=timezone.now())
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.DETAILS, venue=rival, status="succeeded")
        with override_settings(SAMPLE_REPORT_RUN_ID=str(run.pk)):
            response = self.client.get("/sample-report/")
            self.assertEqual(response.status_code, 200)
            body = response.content.decode()
            for secret in ("Casa Secreta", "Luigi", "casasecreta.example", "luigis.example"):
                self.assertNotIn(secret, body)
            self.assertIn("Sample report.", body)
            self.assertRedirects(self.client.get("/tools/restaurant-competitive-analysis/"), "/sample-report/", fetch_redirect_response=False)
            self.assertIn("/sample-report/", self.client.get("/sitemap.xml").content.decode())
