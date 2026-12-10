import json
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.market_data.models import ExtractedMenu, MenuItem, Venue
from apps.menu_analysis.models import Ingredient
from apps.menu_analysis.services import numbers, resolve


def venue_with_menu(place, rows):
    venue = Venue.objects.create(google_place_id=place, name=place)
    menu = ExtractedMenu.objects.create(venue=venue, input_hash=place, status="complete")
    for name, desc, price in rows:
        MenuItem.objects.create(menu=menu, name=name, description=desc, price_min=price)
    resolve.resolve_venue_menu(venue)
    return venue


class NumbersTests(TestCase):
    def setUp(self):
        crab = Ingredient.objects.create(name="crab", category="seafood", allergens=["shellfish"])
        Ingredient.objects.create(name="dungeness crab", category="seafood", parent=crab, allergens=["shellfish"])
        Ingredient.objects.create(name="beef", category="protein")
        Ingredient.objects.create(name="lettuce", category="produce")

    def subject(self):
        return venue_with_menu("s", [
            ("Crab A", "dungeness crab", Decimal("30")), ("Crab B", "dungeness crab", Decimal("34")), ("Crab C", "crab", Decimal("32")),
            ("Beef 1", "beef", Decimal("20")), ("Beef 2", "beef", Decimal("22")), ("Beef 3", "beef", Decimal("18")),
            ("Salad", "lettuce", None), ("Salad 2", "lettuce", None), ("Mystery", "", Decimal("10"))])

    def test_venue_numbers_roll_up_and_missing_price_is_unknown(self):
        n = numbers.venue_numbers(self.subject())
        self.assertEqual(n["items"], 9)
        self.assertEqual(n["ingredients"]["crab"]["items"], 3)  # dungeness crab rolls up into crab
        self.assertEqual(n["ingredients"]["dungeness crab"]["items"], 2)
        self.assertEqual(n["ingredients"]["lettuce"]["median_price"], None)  # unknown, never zero
        self.assertEqual(n["ingredients"]["lettuce"]["priced_items"], 0)
        self.assertEqual(n["allergens"]["shellfish"]["items"], 3)
        self.assertEqual(n["ingredients"]["crab"]["median_price"], Decimal("32"))
        self.assertEqual(n["priced_items"], 7)
        self.assertEqual(n["unresolved_items"], 1)
        self.assertEqual(set(n["proteins"]), {"crab", "beef"})

    def test_premium_needs_enough_priced_dishes_on_both_sides(self):
        n = numbers.venue_numbers(self.subject())
        self.assertGreater(n["ingredients"]["crab"]["premium_vs_without"], 0.5)  # 32 vs median of the rest
        self.assertIsNone(n["ingredients"]["lettuce"]["premium_vs_without"])

    def test_market_compares_per_venue_and_marks_missing_menus(self):
        subject = self.subject()
        rivals = [venue_with_menu(f"c{i}", [(f"Crab {j}", "crab", Decimal("40")) for j in range(3)] + [(f"Beef {j}", "beef", Decimal("25")) for j in range(3)]) for i in range(3)]
        rivals.append(Venue.objects.create(google_place_id="nomenu", name="nomenu"))
        m = numbers.market_numbers(subject, rivals)
        self.assertEqual(m["competitors_with_menu"], 3)
        self.assertEqual(m["competitors_without_menu"], ["nomenu"])
        crab = next(r for r in m["ingredients"] if r["name"] == "crab")
        self.assertEqual((crab["pattern"], crab["competitors_with"], crab["competitors_compared"]), ("recurring_market_pattern", 3, 3))
        self.assertEqual(crab["subject_median_price"], "32.00")
        self.assertEqual(crab["competitor_median_price"], "40.00")
        self.assertEqual(crab["price_position"], "below_competitor_median")
        self.assertEqual(crab["subject_position"], "below_competitor_median")
        self.assertEqual(m["overall_price"]["competitor_median"], "32.50")

    def test_command_prints_json_and_makes_no_ai_call(self):
        subject = self.subject()
        out = StringIO()
        call_command("menu_numbers", venue=subject.google_place_id, venue_only=True, stdout=out)
        self.assertEqual(json.loads(out.getvalue())["items"], 9)


class BeverageTests(TestCase):
    def test_drinks_are_left_out_of_shares_and_prices(self):
        Ingredient.objects.create(name="beef", category="protein")
        Ingredient.objects.create(name="whiskey", category="drink")
        venue = Venue.objects.create(google_place_id="b", name="Bar")
        menu = ExtractedMenu.objects.create(venue=venue, input_hash="b", status="complete")
        for i in range(3):
            MenuItem.objects.create(menu=menu, name=f"Steak {i}", description="beef", category="Entrees", price_min=Decimal("30"))
        MenuItem.objects.create(menu=menu, name="Old Fashioned", description="whiskey", category="Signature Cocktails", price_min=Decimal("12"))
        MenuItem.objects.create(menu=menu, name="Neat Pour", description="whiskey", category="Specials", price_min=Decimal("10"))
        resolve.resolve_venue_menu(venue)
        n = numbers.venue_numbers(venue)
        self.assertEqual((n["items"], n["beverage_items"]), (3, 2))  # by section, and by drink-only ingredients
        self.assertEqual(n["median_price"], Decimal("30"))
        self.assertEqual(n["ingredients"]["beef"]["share"], 1.0)
        self.assertNotIn("whiskey", n["ingredients"])


class MainCoursePriceTests(SimpleTestCase):
    def test_sections_named_like_sides_are_not_main_course(self):
        from types import SimpleNamespace
        from apps.menu_analysis.services.numbers import is_main_course
        self.assertTrue(is_main_course(SimpleNamespace(category="Entrees")))
        self.assertTrue(is_main_course(SimpleNamespace(category="")))
        for name in ("Appetizers", "Sides", "Desserts", "Kids Menu", "Small Plates"):
            self.assertFalse(is_main_course(SimpleNamespace(category=name)), name)
