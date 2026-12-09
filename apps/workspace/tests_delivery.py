from django.test import TestCase

from apps.workspace.tests import make_owner


class DeliveryComparisonTests(TestCase):
    def setUp(self):
        user, _ = make_owner("a@example.com", "Casa Uno")
        self.client.force_login(user)

    def test_requires_login(self):
        self.client.logout()
        self.assertRedirects(self.client.get("/app/delivery/"), "/login/?next=/app/delivery/", fetch_redirect_response=False)

    def test_blank_form_renders_without_results(self):
        response = self.client.get("/app/delivery/")
        self.assertContains(response, "See what delivery apps really cost you.")
        self.assertNotContains(response, "What you keep per order")

    def test_compares_services_best_first(self):
        response = self.client.get("/app/delivery/", {
            "subtotal": "40", "food_cost": "30", "packaging": "1.50",
            "name0": "Service A", "commission0": "30", "name1": "Service B", "commission1": "15", "fees1": "2"})
        body = response.content.decode().split("What you keep per order", 1)[1]
        self.assertContains(response, "What you keep per order")
        self.assertLess(body.index("Service B"), body.index("Service A"))
        self.assertContains(response, "$19.70")  # B: 40 - 17% (6.80) - 12 - 1.50
        self.assertContains(response, "$14.50")  # A: 40 - 30% (12) - 12 - 1.50

    def test_bad_and_missing_input(self):
        response = self.client.get("/app/delivery/", {"subtotal": "x", "commission0": "20"})
        self.assertContains(response, "Enter a valid number.")
        response = self.client.get("/app/delivery/", {"subtotal": "40"})
        self.assertContains(response, "Add at least one delivery service.")
        response = self.client.get("/app/delivery/", {"subtotal": "40", "commission0": "abc"})
        self.assertContains(response, "Enter a valid percentage.")
        self.assertNotContains(response, "What you keep per order")
