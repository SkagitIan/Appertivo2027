from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.market_data.models import ExtractedMenu, MenuItem, Venue
from apps.menu_analysis.models import DishResolution, Ingredient


class OverviewAdminTests(TestCase):
    def setUp(self):
        Ingredient.objects.create(name="shrimp", category="seafood")
        self.venue = Venue.objects.create(google_place_id="v", name="Shrimp Shack", city="X")
        menu = ExtractedMenu.objects.create(venue=self.venue, input_hash="h", status="complete")
        MenuItem.objects.create(menu=menu, name="Shrimp Basket", description="fried shrimp", price_min=12)
        MenuItem.objects.create(menu=menu, name="Mystery", description="")
        self.admin = get_user_model().objects.create_superuser(username="boss", password="x")
        self.client.force_login(self.admin)
        self.url = reverse("admin:menu_analysis_overview")

    def test_requires_staff(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_lists_venues_and_shows_venue_page(self):
        self.assertContains(self.client.get(self.url), "Shrimp Shack")
        page = self.client.get(self.url, {"venue": self.venue.pk})
        self.assertContains(page, "Run code matching")
        self.assertContains(page, "No competitor set")

    def test_code_matching_action_is_free_and_fills_resolutions(self):
        self.client.post(self.url, {"venue": self.venue.pk, "action": "match"})
        self.assertEqual(DishResolution.objects.count(), 2)
        self.assertEqual(DishResolution.objects.get(venue_item__name="Shrimp Basket").status, "matched")

    @override_settings(MENU_ANALYSIS_DISPATCH="queue")
    def test_ai_action_queues_only_within_cap_and_makes_no_call(self):
        self.client.post(self.url, {"venue": self.venue.pk, "action": "match"})
        with patch("apps.menu_analysis.services.ai_resolve._gateway_caller") as gateway, \
                patch("apps.menu_analysis.services.dispatch.transaction.on_commit") as on_commit:
            self.client.post(self.url, {"venue": self.venue.pk, "action": "ai"})
            self.assertTrue(on_commit.called)
            gateway.assert_not_called()

    @override_settings(MENU_ANALYSIS_DISPATCH="queue", MENU_ANALYSIS_MAX_AI_CALLS=0)
    def test_ai_action_refused_over_cap(self):
        self.client.post(self.url, {"venue": self.venue.pk, "action": "match"})
        with patch("apps.menu_analysis.services.dispatch.transaction.on_commit") as on_commit:
            response = self.client.post(self.url, {"venue": self.venue.pk, "action": "ai"}, follow=True)
            on_commit.assert_not_called()
        self.assertContains(response, "Nothing was queued")

    def test_inline_job_runs_the_pass_with_an_injected_caller(self):
        from apps.menu_analysis.services import ai_resolve

        self.client.post(self.url, {"venue": self.venue.pk, "action": "match"})
        item = MenuItem.objects.get(name="Mystery")
        reply = lambda prompt: {"items": [{"item_id": str(item.pk), "ingredients": []}], "term_aliases": []}
        ai_resolve.resolve_with_ai(self.venue, caller=reply)
        self.assertEqual(ai_resolve.plan(self.venue)["items_needing_ai"], 0)
