from unittest.mock import MagicMock

from django.test import TestCase, override_settings

from apps.specials.models import SpecialRequest
from apps.specials.services import SpecialsRefused, generate_specials, preview
from apps.workspace.tests import make_owner

IDEAS = {"ideas": [
    {"name": "Halibut cheeks & leek cream", "description": "Seared cheeks over leek cream.", "price": 24, "uses": ["halibut cheeks", "leeks"], "why": "Uses the cheeks first."},
    {"name": "Soft tomato bisque", "description": "Roasted tomato soup.", "price": None, "uses": ["tomatoes"], "why": "Moves soft tomatoes."},
    {"name": "Bad price", "description": "x", "price": 9999, "uses": [], "why": "y"},
]}


def fake_gateway(payload=IDEAS):
    gateway = MagicMock()
    gateway.generate.return_value = {"request_id": "req-1", "structured_output": payload, "text": ""}
    return gateway


class SpecialsServiceTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("s@example.com", "Casa Uno")

    def test_generates_and_cleans_ideas(self):
        record, reused = generate_specials(self.restaurant, "halibut cheeks, leeks, tomatoes", user=self.user, gateway=fake_gateway())
        self.assertFalse(reused)
        self.assertEqual(len(record.ideas), 3)
        self.assertEqual(record.ideas[0]["price"], "24.00")
        self.assertEqual(record.ideas[2]["price"], "")  # out-of-range price dropped
        prompt = record.restaurant.special_requests.count()
        self.assertEqual(prompt, 1)

    def test_identical_ask_is_not_resent(self):
        gateway = fake_gateway()
        generate_specials(self.restaurant, "halibut cheeks", gateway=gateway)
        _, reused = generate_specials(self.restaurant, "Halibut  cheeks", gateway=gateway)
        self.assertTrue(reused)
        self.assertEqual(gateway.generate.call_count, 1)

    @override_settings(SPECIALS={"MAX_PER_DAY": 1, "MAX_OUTPUT_TOKENS": 500})
    def test_daily_cap_blocks_before_calling(self):
        gateway = fake_gateway()
        generate_specials(self.restaurant, "halibut cheeks", gateway=gateway)
        with self.assertRaises(SpecialsRefused):
            generate_specials(self.restaurant, "different thing", gateway=gateway)
        self.assertEqual(gateway.generate.call_count, 1)

    def test_rejects_empty_and_oversized_input(self):
        gateway = fake_gateway()
        with self.assertRaises(SpecialsRefused):
            generate_specials(self.restaurant, " ", gateway=gateway)
        with self.assertRaises(SpecialsRefused):
            generate_specials(self.restaurant, "x" * 2000, gateway=gateway)
        gateway.generate.assert_not_called()

    def test_unusable_response_saves_nothing(self):
        with self.assertRaises(ValueError):
            generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway({"ideas": []}))
        self.assertEqual(SpecialRequest.objects.count(), 0)

    def test_preview_makes_no_call(self):
        info = preview(self.restaurant, "halibut cheeks")
        self.assertEqual(info["ai_calls"], 1)
        self.assertFalse(info["cached"])


class SpecialsViewTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("v@example.com", "Casa Uno")

    def test_requires_login(self):
        self.assertEqual(self.client.get("/app/specials/").status_code, 302)

    def test_page_renders_for_owner_and_catalog_lists_it_ready(self):
        self.client.force_login(self.user)
        response = self.client.get("/app/specials/")
        self.assertContains(response, "Turn what you have into tonight")

    def test_post_saves_and_shows_ideas(self):
        from unittest.mock import patch

        self.client.force_login(self.user)
        with patch("apps.specials.services.AIGateway", return_value=fake_gateway()):
            response = self.client.post("/app/specials/generate/", {"ingredients": "halibut cheeks, leeks"})
        self.assertRedirects(response, "/app/specials/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/app/specials/"), "Halibut cheeks &amp; leek cream")

    def test_other_orgs_drafts_are_not_shown(self):
        other_user, other = make_owner("o@example.com", "Other")
        SpecialRequest.objects.create(restaurant=other, ingredients="secret", input_hash="h", ideas=[{"name": "Secret dish", "description": "", "price": "", "why": "", "uses": []}])
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get("/app/specials/"), "Secret dish")
