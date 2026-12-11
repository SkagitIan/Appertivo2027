from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Organization, OrganizationMembership
from apps.market_data.models import CompetitorChoice, CompetitorSet, CompetitorEntry, ExtractedMenu, MenuItem, Venue
from apps.menu_analysis.models import Ingredient
from apps.restaurants.models import Restaurant
from apps.review_analysis.models import ReviewAnalysisRun
from apps.review_analysis.services.runner import competitors_for_restaurant

User = get_user_model()


def make_world(staff):
    user = User.objects.create_user(username="ian" if staff else "owner", password="x", is_staff=staff)
    org = Organization.objects.create(name="Org", slug="org" + str(staff))
    OrganizationMembership.objects.create(organization=org, user=user)
    subject = Venue.objects.create(google_place_id=f"s{staff}", name="Max Dale's")
    restaurant = Restaurant.objects.create(organization=org, name="Max Dale's", venue=subject)
    rivals = [Venue.objects.create(google_place_id=f"c{i}{staff}", name=f"Rival {i}") for i in range(3)]
    cset = CompetitorSet.objects.create(subject=subject, status="resolved")
    for i, rival in enumerate(rivals):
        CompetitorEntry.objects.create(competitor_set=cset, venue=rival, match_status="matched", ai_name=rival.name, rank=i + 1)
    return user, restaurant, subject, rivals


class StaffBarTests(TestCase):
    def test_bar_shows_for_staff_only(self):
        user, *_ = make_world(staff=True)
        self.client.force_login(user)
        page = self.client.get(reverse("app-overview"))
        self.assertContains(page, "Staff console")
        self.assertContains(page, "This customer's tools")
        self.client.logout()
        owner, *_ = make_world(staff=False)
        self.client.force_login(owner)
        self.assertNotContains(self.client.get(reverse("app-overview")), "Staff console")

    def test_owner_cannot_use_actions(self):
        owner, *_ = make_world(staff=False)
        self.client.force_login(owner)
        self.assertEqual(self.client.post(reverse("app-staff-action", args=["all"])).status_code, 404)

    def test_preview_makes_no_ai_call_and_leaves_no_run(self):
        user, *_ = make_world(staff=True)
        self.client.force_login(user)
        with patch("apps.menu_analysis.services.ai_resolve._gateway_caller") as gateway:
            response = self.client.post(reverse("app-staff-action", args=["preview"]), follow=True)
            gateway.assert_not_called()
        self.assertContains(response, "Preview: no calls were made")
        self.assertFalse(ReviewAnalysisRun.objects.exists())

    def test_match_is_free_and_run_all_queues_within_caps(self):
        user, _, subject, rivals = make_world(staff=True)
        Ingredient.objects.create(name="shrimp", category="seafood")
        menu = ExtractedMenu.objects.create(venue=subject, input_hash="h", status="complete")
        MenuItem.objects.create(menu=menu, name="Shrimp", description="fried shrimp")
        self.client.force_login(user)
        with override_settings(REVIEW_ANALYSIS_DISPATCH="queue", MENU_ANALYSIS_DISPATCH="queue"), \
                patch("apps.review_analysis.services.dispatch.transaction.on_commit") as queued:
            response = self.client.post(reverse("app-staff-action", args=["all"]), follow=True)
        self.assertContains(response, "Menus matched (free)")
        self.assertContains(response, "Review analysis queued")
        self.assertTrue(queued.called)
        run = ReviewAnalysisRun.objects.get()
        self.assertEqual(run.competitors.count(), 3)

    @override_settings(REVIEW_ANALYSIS_MAX_AI_CALLS=0)
    def test_review_analysis_refused_over_cap(self):
        user, *_ = make_world(staff=True)
        self.client.force_login(user)
        response = self.client.post(reverse("app-staff-action", args=["reviews"]), follow=True)
        self.assertContains(response, "not started")
        self.assertFalse(ReviewAnalysisRun.objects.exists())

    def test_owner_choices_are_honored(self):
        _, restaurant, subject, rivals = make_world(staff=True)
        CompetitorChoice.objects.create(restaurant=restaurant, venue=rivals[0], choice="exclude")
        extra = Venue.objects.create(google_place_id="extra", name="Added")
        CompetitorChoice.objects.create(restaurant=restaurant, venue=extra, choice="include")
        names = {v.name for v in competitors_for_restaurant(restaurant)}
        self.assertEqual(names, {"Rival 1", "Rival 2", "Added"})


class FullContextButtonTests(TestCase):
    def test_preview_makes_no_call_and_owners_cannot_reach_it(self):
        user, *_ = make_world(staff=True)
        self.client.force_login(user)
        with patch("apps.market_synthesis.services.runner.AIGateway") as gw:
            response = self.client.post(reverse("app-staff-action", args=["synthesis-preview"]), follow=True)
        gw.assert_not_called()
        self.assertContains(response, "Full-context pack")
        owner, *_ = make_world(staff=False)
        self.client.force_login(owner)
        self.assertEqual(self.client.post(reverse("app-staff-action", args=["synthesis"])).status_code, 404)


    def test_compare_button_queues_the_comparison_provider(self):
        user, *_ = make_world(staff=True)
        self.client.force_login(user)
        with patch("apps.workspace.staff_tools.synthesis_dispatch.start") as start, patch("apps.workspace.staff_tools._need_venue") as need:
            subject = type("V", (), {"pk": 1})()
            need.return_value = (type("R", (), {"organization": None})(), subject, [object()])
            with patch("apps.workspace.staff_tools.synthesis_runner.plan", return_value={"within_cap": True, "planned_ai_calls": 1, "approx_input_tokens": 10, "provider": "gemini"}), \
                    patch("apps.workspace.staff_tools.synthesis_runner.create_run") as create:
                self.client.post(reverse("app-staff-action", args=["synthesis-compare"]))
        self.assertEqual(create.call_args.kwargs["provider"], "gemini")
        start.assert_called_once()

    def test_backfill_button_queues_one_job_and_owners_cannot_reach_it(self):
        user, *_ = make_world(staff=True)
        self.client.force_login(user)
        subject = type("V", (), {"pk": 7, "name": "Max", "google_place_id": "p"})()
        plan = {"blocked": False, "start": "2026-08-12", "end": "2026-12-10", "review_cap": 200, "stored_in_window": 17}
        with patch("apps.workspace.staff_tools._need_venue", return_value=(object(), subject, [])), patch("apps.workspace.staff_tools.review_backfill.plan", return_value=plan), \
                patch("apps.market_data.tasks.backfill_reviews") as job, self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("app-staff-action", args=["backfill-reviews"]))
        job.defer.assert_called_once_with(venue_id=7)
        owner, *_ = make_world(staff=False)
        self.client.force_login(owner)
        self.assertEqual(self.client.post(reverse("app-staff-action", args=["backfill-reviews"])).status_code, 404)
