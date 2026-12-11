from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.competitive_analysis.models import Menu, MenuItem
from apps.delivery_builder.models import DeliveryBuild
from apps.delivery_builder.services import build as service
from apps.workspace.tests import make_owner

SETTINGS = {"MAX_PER_DAY": 2, "MAX_INPUT_TOKENS": 120000, "MAX_OUTPUT_TOKENS": 16000, "TIMEOUT": 5, "DISPATCH": "inline"}

MENU = [("Brisket Bowl", "Mains", "16.00"), ("Fish & Chips", "Mains", "18.00"), ("Chili Mac", "Mains", "14.00"), ("Add Bacon", "Add-ons", "2.00"), ("Fry Sauce", "Sauces", "1.00")]


def make_menu(restaurant, items=MENU):
    menu = Menu.objects.create(restaurant=restaurant, name="Owner menu", source_url="https://app.appertivo.com/owner-menus/t", sales_channel="owner_submitted",
                               content_hash="h", observed_at=timezone.now(), extraction_method="openai_structured")
    for name, section, price in items:
        MenuItem.objects.create(menu=menu, section=section, original_name=name, normalized_category=section.lower(), description="", base_price=price,
                                duplicate_key=name.lower(), verification_status="owner_submitted")
    return menu


def answer(**over):
    base = {
        "delivery_menu": [
            {"name": "Fish & Chips", "decision": "on", "margin_signal": "high", "travels": "risky", "guest_praise": False, "why": "Crisp fries soften.", "evidence_ids": ["I1"]},
            {"name": "Chili Mac", "decision": "on", "margin_signal": "medium", "travels": "great", "guest_praise": False, "why": "Holds heat.", "evidence_ids": ["R1", "ZZ9"]},
            {"name": "Brisket Bowl — $16", "decision": "on", "margin_signal": "high", "travels": "great", "guest_praise": False, "why": "Guests praise it.", "evidence_ids": ["R2"]},
            {"name": "Add Bacon", "decision": "on", "margin_signal": "high", "travels": "great", "guest_praise": False, "why": "x", "evidence_ids": []},
            {"name": "Mystery Dish", "decision": "on", "margin_signal": "high", "travels": "great", "guest_praise": False, "why": "x", "evidence_ids": []},
        ],
        "launch_ideas": [
            {"name": "Brisket Mac Bake", "description": "Baked.", "built_from": ["brisket", "mac"], "why_margin": "a", "why_travels": "b", "why_here": "c", "suggested_price": 90, "price_basis": "like the $16 bowl", "evidence_ids": ["R2"]},
            {"name": "No Ingredients", "description": "", "built_from": [], "why_margin": "", "why_travels": "", "why_here": "", "suggested_price": 10, "price_basis": "", "evidence_ids": []},
        ],
        "gaps": [{"headline": "No chowder", "detail": "Nearby menus list it.", "evidence_ids": ["I2", "nope"]}],
        "data_notes": ["Thin menu."],
    }
    base.update(over)
    return base


def context(restaurant, items=None):
    from apps.workspace.menu_source import restaurant_menu

    return {"text": "PACK", "ids": {"I1", "I2", "R1", "R2"}, "menu": restaurant_menu(restaurant), "competitors": 3}


class CheckTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno")
        make_menu(self.restaurant)

    def check(self, output=None):
        return service.check(output or answer(), context(self.restaurant))

    def test_ranks_by_margin_then_travel_and_marks_best_margin(self):
        result = self.check()
        self.assertEqual([d["name"] for d in result["menu"]], ["Brisket Bowl", "Chili Mac"])
        self.assertEqual([d["rank"] for d in result["menu"]], [1, 2])
        self.assertTrue(result["menu"][0]["best_margin"] and not result["menu"][1]["best_margin"])
        self.assertEqual(result["menu"][0]["price"], "16.00")  # the owner's own menu price, not the model's text

    def test_guest_favorites_rise_above_a_higher_margin_dish_that_nobody_names(self):
        output = answer(delivery_menu=[
            {"name": "Brisket Bowl", "decision": "on", "margin_signal": "high", "travels": "great", "guest_praise": False, "why": "a", "evidence_ids": []},
            {"name": "Chili Mac", "decision": "on", "margin_signal": "low", "travels": "great", "guest_praise": True, "why": "b", "evidence_ids": ["R1"]}])
        result = self.check(output)
        self.assertEqual([d["name"] for d in result["menu"]], ["Chili Mac", "Brisket Bowl"])
        self.assertTrue(result["menu"][1]["best_margin"] and not result["menu"][0]["best_margin"])

    def test_a_launch_idea_that_repeats_an_existing_dish_is_dropped(self):
        ideas = [{"name": "Chili Mac Bake", "description": "", "built_from": ["mac"], "why_margin": "", "why_travels": "", "why_here": "", "suggested_price": 14, "price_basis": "x", "evidence_ids": []},
                 {"name": "Brisket Mac Bake", "description": "", "built_from": ["brisket"], "why_margin": "", "why_travels": "", "why_here": "", "suggested_price": 15, "price_basis": "y", "evidence_ids": []}]
        result = self.check(answer(launch_ideas=ideas))
        self.assertEqual([i["name"] for i in result["ideas"]], ["Brisket Mac Bake"])
        self.assertTrue(any("repeated a dish" in n for n in result["notes"]))

    def test_risky_dishes_are_never_on_and_addons_and_unknown_names_are_dropped(self):
        result = self.check()
        self.assertEqual([d["name"] for d in result["off"]], ["Fish & Chips"])
        names = [d["name"] for d in result["menu"] + result["off"]]
        self.assertNotIn("Add Bacon", names)
        self.assertNotIn("Mystery Dish", names)
        self.assertTrue(any("not on your menu" in note for note in result["notes"]))

    def test_evidence_ids_must_exist_in_the_pack(self):
        result = self.check()
        self.assertEqual(result["menu"][1]["evidence"], ["R1"])
        self.assertEqual(result["gaps"][0]["evidence"], ["I2"])

    def test_launch_price_stays_near_the_owners_prices_and_ideas_need_ingredients(self):
        result = self.check()
        self.assertEqual(len(result["ideas"]), 1)
        self.assertEqual(Decimal(result["ideas"][0]["price"]), Decimal("22.50"))  # 90 clamped to 18 * 1.25

    def test_no_price_when_the_menu_has_no_prices(self):
        restaurant = make_owner("b@example.com", "Casa Dos")[1]
        make_menu(restaurant, [("Brisket Bowl", "Mains", None), ("Chili Mac", "Mains", None)])
        output = answer(delivery_menu=[{"name": "Brisket Bowl", "decision": "on", "margin_signal": "high", "travels": "great", "why": "ok", "evidence_ids": []}])
        result = service.check(output, context(restaurant))
        self.assertIsNone(result["ideas"][0]["price"])
        self.assertFalse(result["priced"])

    def test_nothing_matching_the_menu_is_an_error(self):
        with self.assertRaises(ValueError):
            self.check(answer(delivery_menu=[{"name": "Nope", "decision": "on", "margin_signal": "high", "travels": "great", "why": "", "evidence_ids": []}]))


@override_settings(DELIVERY_BUILDER=SETTINGS)
class BuildFlowTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno")
        make_menu(self.restaurant)
        self.client.force_login(self.user)
        patcher = patch.object(service, "context_for", side_effect=lambda r: context(r))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_build(self, output=None):
        with patch.object(service, "AIGateway") as gateway:
            gateway.return_value.generate.return_value = {"structured_output": output or answer(), "usage": {}, "model": "m", "request_id": "r"}
            response = self.client.post("/app/delivery/build/")
        return response, gateway.return_value.generate

    def test_requires_login(self):
        self.client.logout()
        self.assertRedirects(self.client.get("/app/delivery/"), "/login/?next=/app/delivery/", fetch_redirect_response=False)

    def test_build_makes_one_call_and_the_page_shows_ranked_results(self):
        response, generate = self.run_build()
        self.assertRedirects(response, "/app/delivery/", fetch_redirect_response=False)
        self.assertEqual(generate.call_count, 1)
        page = self.client.get("/app/delivery/")
        self.assertContains(page, "Best margin")
        self.assertContains(page, "Brisket Bowl")
        self.assertContains(page, "Brisket Mac Bake")
        self.assertNotContains(page, "Mystery Dish")

    def test_identical_build_is_reused_without_a_second_call(self):
        self.run_build()
        _, generate = self.run_build()
        generate.assert_not_called()
        self.assertEqual(DeliveryBuild.objects.count(), 2)
        self.assertIsNotNone(DeliveryBuild.objects.first().reused_from)

    def test_daily_cap_blocks_a_new_build(self):
        for index in range(2):
            DeliveryBuild.objects.create(restaurant=self.restaurant, prompt_version="x", input_hash=f"old{index}", ai_calls=1, status="complete")
        response, generate = self.run_build()
        generate.assert_not_called()
        self.assertContains(self.client.get(response.url), "limit")

    @override_settings(DELIVERY_BUILDER={**SETTINGS, "MAX_INPUT_TOKENS": 2})
    def test_token_cap_blocks_before_any_call(self):
        _, generate = self.run_build()
        generate.assert_not_called()
        self.assertEqual(DeliveryBuild.objects.count(), 0)

    def test_a_failed_call_is_kept_and_does_not_break_the_page(self):
        with patch.object(service, "AIGateway") as gateway:
            gateway.return_value.generate.side_effect = RuntimeError("provider down")
            self.client.post("/app/delivery/build/")
        build = DeliveryBuild.objects.get()
        self.assertEqual((build.status, build.ai_calls), ("failed", 1))
        self.assertContains(self.client.get("/app/delivery/"), "didn't finish")

    def test_other_organizations_never_see_a_build(self):
        self.run_build()
        other, _ = make_owner("c@example.com", "Casa Tres")
        self.client.force_login(other)
        page = self.client.get("/app/delivery/")
        self.assertNotContains(page, "Brisket Bowl")
        self.assertContains(page, "add your menu")


@override_settings(DELIVERY_BUILDER=SETTINGS)
class ContextTests(TestCase):
    def test_refuses_without_a_menu_or_a_venue(self):
        _, restaurant = make_owner("a@example.com", "Casa Uno")
        with self.assertRaises(service.BuildRefused):
            service.context_for(restaurant)
        make_menu(restaurant)
        with self.assertRaises(service.BuildRefused):  # menu but no Google venue yet
            service.context_for(restaurant)

    def test_owner_menu_rows_are_added_to_the_pack(self):
        from apps.market_data.models import Venue

        _, restaurant = make_owner("a@example.com", "Casa Uno")
        make_menu(restaurant)
        restaurant.venue = Venue.objects.create(google_place_id="p-1", name="Casa Uno")
        restaurant.save()
        context = service.context_for(restaurant)
        self.assertIn("| Brisket Bowl | Mains | $16.00 |", context["text"])
        self.assertIn("O2", context["ids"])

    def test_preview_needs_no_ai_call(self):
        from apps.market_data.models import Venue

        _, restaurant = make_owner("a@example.com", "Casa Uno")
        make_menu(restaurant)
        restaurant.venue = Venue.objects.create(google_place_id="p-1", name="Casa Uno")
        restaurant.save()
        with patch.object(service, "AIGateway") as gateway:
            info = service.estimate(restaurant)
        gateway.assert_not_called()
        self.assertEqual((info["planned_ai_calls"], info["builds_left_today"]), (1, 2))


class ProfileTests(TestCase):
    def test_profile_says_what_kind_of_restaurant_it_is(self):
        from apps.market_data.models import Venue

        _, restaurant = make_owner("p@example.com", "Casa Uno")
        restaurant.venue = Venue.objects.create(google_place_id="p-9", name="Casa Uno", primary_type="steak_house", places_normalized={
            "primary_type_display_name": {"text": "Steak House"}, "types": ["steak_house", "bar", "point_of_interest"], "price_level": "PRICE_LEVEL_MODERATE",
            "price_range": {"startPrice": {"units": "20"}, "endPrice": {"units": "70"}}, "rating": 4.5, "user_rating_count": 100,
            "editorial_summary": {"text": "Surf n turf in a lodgelike room."}, "service_attributes": {"dineIn": True, "takeout": True, "delivery": False, "liveMusic": False}})
        text = service.profile_text(restaurant)
        for expected in ("Steak House", "steak house, bar", "$20 to $70", "Surf n turf", "dine-in, takeout", "Does not offer: delivery"):
            self.assertIn(expected, text)
        self.assertNotIn("point of interest", text)
