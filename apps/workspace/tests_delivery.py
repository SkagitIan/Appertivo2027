from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.competitive_analysis.models import Menu, MenuItem
from apps.delivery_menu.models import ItemRecommendation
from apps.workspace.tests import make_owner


class DeliveryMenuTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno")
        self.client.force_login(self.user)

    def make_menu(self, name="Burger", price="18.00"):
        menu = Menu.objects.create(
            restaurant=self.restaurant, name="Owner menu",
            source_url="https://app.appertivo.com/owner-menus/test",
            sales_channel="owner_submitted", content_hash=name.lower(),
            observed_at=timezone.now(), extraction_method="openai_structured",
        )
        item = MenuItem.objects.create(
            menu=menu, section="Mains", original_name=name,
            normalized_category="mains", description="", base_price=price,
            duplicate_key=name.lower(), verification_status="owner_submitted",
        )
        return menu, item

    def test_requires_login(self):
        self.client.logout()
        self.assertRedirects(self.client.get("/app/delivery/"), "/login/?next=/app/delivery/", fetch_redirect_response=False)

    def test_menu_intake_page_explains_reusable_menu_record(self):
        response = self.client.get("/app/delivery/")
        self.assertContains(response, "Give us your menu")
        self.assertContains(response, "reusable menu record")
        self.assertContains(response, "Read my menu")

    @patch("apps.delivery_menu.views.acquire_menu")
    def test_import_saves_menu_and_shows_recommendations(self, acquire):
        menu, _ = self.make_menu()
        acquire.return_value = menu
        response = self.client.post("/app/delivery/import/", {"menu_text": "Burger $18"})
        self.assertRedirects(response, "/app/delivery/", fetch_redirect_response=False)
        self.assertEqual(ItemRecommendation.objects.count(), 1)
        self.assertContains(self.client.get("/app/delivery/"), "Burger")

    def test_apply_plan_persists_owner_choices(self):
        menu, _ = self.make_menu("Fries", "6.00")
        from apps.delivery_menu.services import analyze_menu
        analysis = analyze_menu(self.restaurant, menu)
        recommendation = analysis.recommendations.get()
        response = self.client.post("/app/delivery/apply/", {f"include_{recommendation.pk}": "on", f"price_{recommendation.pk}": "7.00"})
        self.assertRedirects(response, "/app/delivery/", fetch_redirect_response=False)
        plan_item = analysis.plans.get().items.get()
        self.assertEqual(str(plan_item.final_price), "7.00")
