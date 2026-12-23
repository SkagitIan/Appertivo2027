from datetime import timedelta
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.activity.models import ActivityEvent
from apps.billing.models import Purchase
from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorChoice, Venue
from apps.price_check.tests.test_owner import owner_with_venue, menu_for
from apps.workspace.feedback import feedback_text
from apps.workspace.models import Feedback
from .funnel import snapshot


class AppertivoTests(TestCase):
    def setUp(self):
        self.owner, self.restaurant, self.venue = owner_with_venue()
        self.client.force_login(self.owner)
        self.staff = User.objects.create_user(username="staff", is_staff=True)
        self.org = self.restaurant.organization
        menu_for(self.venue, [("Burger", 12)])
        rival = Venue.objects.create(google_place_id="r", name="Rival")
        menu_for(rival, [("Burger", 15), ("Burger", 17)])
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")

    def test_first_view_and_rating(self):
        page = self.client.get(reverse("app-pricecheck"))
        self.assertContains(page, "Good match?")
        row = page.context["rows"][0]
        self.assertEqual((row["median"], len(row["peers"])), (15, 1))
        rating = row["peers"][0]["rating"]
        payload = {"tool": "pricecheck", "subject": "untrusted", "ref": rating["token"], "verdict": "down"}
        self.assertEqual(self.client.post("/app/feedback/", payload).status_code, 200)
        reloaded = self.client.get(reverse("app-pricecheck"))
        self.assertContains(reloaded, "Flagged for review")
        self.assertEqual(ActivityEvent.objects.filter(event_type="pricegap_result").count(), 1)
        self.assertEqual(snapshot("30")["counts"]["matched"], 1)
        self.assertEqual(feedback_text(self.org), "")
        self.client.force_login(self.staff)
        dashboard = self.client.get(reverse("staff-home"))
        self.assertContains(dashboard, "Burger $12.00 vs Rival · Burger $15.00")
        self.assertContains(dashboard, "1 flagged")
        self.client.force_login(self.owner)
        self.client.post("/app/feedback/", {**payload, "verdict": "up"})
        self.assertEqual(Feedback.objects.get().verdict, "up")
        self.assertEqual(snapshot("30")["votes"], {"up": 1, "down": 0})
        self.assertEqual(self.client.post("/app/feedback/", {**payload, "ref": "bad"}).status_code, 404)
        other, _, _ = owner_with_venue("other@example.com", "Other", place_id="other")
        self.client.force_login(other)
        self.assertEqual(self.client.post("/app/feedback/", payload).status_code, 404)

    def test_counts_people_and_applied_payments(self):
        User.objects.create_user(username="earlier", date_joined=timezone.now() - timedelta(days=35))
        for status in ("complete", "failed"):
            run = AcquisitionRun.objects.create(subject=self.venue, organization=self.org, restaurant=self.restaurant,
                                                initiated_by=self.owner, kind="price", status=status)
            AcquisitionTask.objects.create(run=run, kind="discover")
        sale = Purchase.objects.create(organization=self.org, stripe_session_id="test", paid=True)
        self.assertEqual(snapshot("30")["counts"]["paid"], 0)
        sale.applied = True
        sale.save()
        self.assertEqual(snapshot("30")["counts"], dict(total=1, linked=1, scanned=1, finished=1, matched=0, paid=1, empty=0, failed=1))
        self.assertEqual(snapshot("all")["counts"]["total"], 2)
        self.assertEqual(snapshot("invalid")["period"], "30")

    def test_empty_result_is_not_a_match_and_loading_is_not_empty(self):
        from apps.price_check.signals import prepare

        run = AcquisitionRun.objects.create(subject=self.venue, organization=self.org, restaurant=self.restaurant,
                                            initiated_by=self.owner, kind="price", status="complete")
        state = dict(run=run, working=False, running=False, waiting_on_model=False, has_results=False)
        prepare(self.owner, self.restaurant, {**state, "waiting_on_model": True})
        prepare(self.staff, self.restaurant, state)
        self.assertEqual(snapshot("30")["counts"]["empty"], 0)
        prepare(self.owner, self.restaurant, state)
        counts = snapshot("30")["counts"]
        self.assertEqual((counts["empty"], counts["matched"]), (1, 0))
