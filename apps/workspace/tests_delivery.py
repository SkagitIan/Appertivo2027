from unittest.mock import patch

from django.test import TestCase

from apps.delivery_menu.models import ItemRecommendation
from apps.menu_acquisition.models import MenuHouseFile
from apps.workspace.tests import make_owner


class DeliveryMenuTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno")
        self.client.force_login(self.user)

    def test_requires_login(self):
        self.client.logout()
        self.assertRedirects(self.client.get("/app/delivery/"), "/login/?next=/app/delivery/", fetch_redirect_response=False)

    def test_menu_intake_page_explains_reusable_house_file(self):
        response = self.client.get("/app/delivery/")
        self.assertContains(response, "Give us your menu")
        self.assertContains(response, "reusable menu record")
        self.assertContains(response, "Read my menu")

    @patch("apps.delivery_menu.views.acquire_menu")
    def test_import_saves_menu_and_shows_recommendations(self, acquire):
        house_file = MenuHouseFile.objects.create(
            restaurant=self.restaurant, status=MenuHouseFile.Status.READY,
            normalized_menu={"items": [{"name": "Burger", "category": "Mains", "description": "", "price": 18, "price_text": "$18", "ingredients": [], "modifiers": []}]},
        )
        acquire.return_value = house_file
        response = self.client.post("/app/delivery/import/", {"menu_text": "Burger $18"})
        self.assertRedirects(response, "/app/delivery/", fetch_redirect_response=False)
        self.assertEqual(ItemRecommendation.objects.count(), 1)
        self.assertContains(self.client.get("/app/delivery/"), "Burger")

    def test_apply_plan_persists_owner_choices(self):
        house_file = MenuHouseFile.objects.create(
            restaurant=self.restaurant, status=MenuHouseFile.Status.READY,
            normalized_menu={"items": [{"name": "Fries", "category": "Sides", "description": "", "price": 6, "price_text": "$6", "ingredients": [], "modifiers": []}]},
        )
        from apps.delivery_menu.services import analyze_menu
        analysis = analyze_menu(self.restaurant, house_file)
        recommendation = analysis.recommendations.get()
        response = self.client.post("/app/delivery/apply/", {f"include_{recommendation.pk}": "on", f"price_{recommendation.pk}": "7.00"})
        self.assertRedirects(response, "/app/delivery/", fetch_redirect_response=False)
        plan_item = analysis.plans.get().items.get()
        self.assertEqual(str(plan_item.final_price), "7.00")

