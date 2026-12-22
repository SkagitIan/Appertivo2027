from decimal import Decimal

from django.test import TestCase

from apps.market_data.models import ExtractedMenu, MenuItem, Venue
from apps.menu_analysis import api
from apps.menu_analysis.models import DishIngredient, Ingredient


def venue_with_menu(place, rows):
    """rows: [(section, name, ingredient names, price)]. Links ingredients the way the menu matcher would."""
    v = Venue.objects.create(google_place_id=place, name=place.upper())
    menu = ExtractedMenu.objects.create(venue=v, input_hash=place, status="complete")
    for section, name, ingredients, price in rows:
        item = MenuItem.objects.create(menu=menu, name=name, category=section, price_min=price)
        for ingredient in ingredients:
            DishIngredient.objects.create(venue=v, venue_item=item, ingredient=Ingredient.objects.get(name=ingredient), provenance="listed")
    return v


class DishPriceCheckTests(TestCase):
    def setUp(self):
        for name, category in (("beef", "protein"), ("salmon", "seafood"), ("potato", "produce"), ("chicken", "protein")):
            Ingredient.objects.create(name=name, category=category)
        self.subject = venue_with_menu("subj", [
            ("Entrees", "Ribeye", ["beef", "potato"], Decimal("48")),
            ("Entrees", "Salmon", ["salmon"], Decimal("30")),
            ("Entrees", "Chicken", ["chicken"], None),
            ("Sides", "Fries", ["potato"], Decimal("7")),
        ])
        self.peers = [
            venue_with_menu("p1", [("Entrees", "Strip", ["beef"], Decimal("40")), ("Entrees", "Salmon plate", ["salmon", "potato"], Decimal("28"))]),
            venue_with_menu("p2", [("Entrees", "Filet", ["beef"], Decimal("44")), ("Entrees", "Cedar salmon", ["salmon"], Decimal("32"))]),
            venue_with_menu("p3", [("Mains", "NY steak", ["beef"], Decimal("38"))]),
        ]

    def check(self, peers=None):
        return api.dish_price_check(self.subject, self.peers if peers is None else peers)

    def row(self, result, name):
        return next(r for r in result["dishes"] if r["name"] == name)

    def test_compares_main_dishes_with_a_meat_or_fish_and_leaves_sides_out(self):
        result = self.check()
        self.assertEqual({r["name"] for r in result["dishes"]}, {"Ribeye", "Salmon", "Chicken"})  # fries are a side without a meat or fish
        ribeye = self.row(result, "Ribeye")
        self.assertEqual((ribeye["status"], ribeye["peers_with_match"]), ("compared", 3))
        self.assertEqual((ribeye["low"], ribeye["median"], ribeye["high"]), (Decimal("38"), Decimal("40"), Decimal("44")))
        self.assertEqual(ribeye["position"], "above")
        self.assertEqual(ribeye["gap"], Decimal("8"))

    def test_a_thin_match_is_shown_with_its_peer_count_and_no_match_is_not_guessed(self):
        result = self.check()
        salmon = self.row(result, "Salmon")  # only two peers list salmon: still shown, resting on two
        self.assertEqual((salmon["status"], salmon["peers_with_match"]), ("compared", 2))
        self.assertEqual(result["thin_below"], 3)
        chicken_less = api.dish_price_check(self.subject, [venue_with_menu("z", [("Entrees", "Salad", ["potato"], Decimal("9"))])])
        self.assertEqual(self.row(chicken_less, "Salmon")["status"], "not_enough_matches")

    def test_dish_without_a_price_is_not_compared(self):
        self.assertEqual(self.row(self.check(), "Chicken")["status"], "no_price")

    def test_a_peer_with_many_matching_dishes_counts_once(self):
        p4 = venue_with_menu("p4", [("Entrees", f"Steak {i}", ["beef"], Decimal("60")) for i in range(5)])
        ribeye = self.row(self.check(self.peers + [p4]), "Ribeye")
        self.assertEqual(ribeye["peers_with_match"], 4)
        self.assertEqual(ribeye["median"], Decimal("42"))  # one price per peer: 38, 40, 44, 60

    def test_loose_matches_are_listed_but_never_priced_against(self):
        combo = venue_with_menu("combo", [("Entrees", "Steak and prawns", ["beef", "salmon", "chicken"], Decimal("40"))])
        ribeye = self.row(self.check([combo]), "Ribeye")
        self.assertEqual(ribeye["peers_with_match"], 0)
        self.assertEqual([m["strength"] for m in ribeye["matches"]], ["loose"])

    def test_peers_without_menu_prices_are_reported(self):
        empty = Venue.objects.create(google_place_id="empty", name="EMPTY")
        result = self.check(self.peers + [empty])
        self.assertEqual(result["peers_with_prices"], 3)
        self.assertFalse(next(p for p in result["peers"] if p["venue"] == "EMPTY")["has_menu"])

    def test_confidence_labels_thin_and_market_sized_samples(self):
        result = self.check()
        self.assertEqual(self.row(result, "Ribeye")["confidence"], "medium")
        self.assertEqual(self.row(result, "Salmon")["confidence"], "low")
        self.assertTrue(self.row(result, "Ribeye")["claimable"])


class DishFormTests(TestCase):
    def test_a_dip_or_burger_is_not_compared_with_a_steak_plate(self):
        from apps.menu_analysis.services.dish_compare import _form

        self.assertEqual(_form("Prime Rib Dip", "Specialty"), "sandwich")
        self.assertEqual(_form("Prime Burger", "Specialty"), "burger")
        self.assertEqual(_form("Filet Mignon", "Entree"), "plate")
        self.assertEqual(_form("Steak Frites", "Specialty"), "plate")


class ExactCutTests(TestCase):
    def setUp(self):
        Ingredient.objects.create(name="beef", category="protein")
        self.subject = venue_with_menu("subj", [("Entrees", "Ribeye", ["beef"], Decimal("50")), ("Entrees", "Steak Dinner", ["beef"], Decimal("40"))])

    def test_same_cut_is_used_when_three_peers_have_it_and_generic_dish_uses_all_beef(self):
        peers = [venue_with_menu(f"p{i}", [("Entrees", "Ribeye", ["beef"], Decimal(60 + i)), ("Entrees", "Filet", ["beef"], Decimal(30))]) for i in range(3)]
        result = api.dish_price_check(self.subject, peers)
        ribeye = next(r for r in result["dishes"] if r["name"] == "Ribeye")
        generic = next(r for r in result["dishes"] if r["name"] == "Steak Dinner")
        self.assertEqual((ribeye["basis"], ribeye["median"]), ("exact", Decimal("61")))
        self.assertEqual(generic["basis"], "similar")

    def test_falls_back_to_similar_dishes_when_no_peer_has_the_cut(self):
        peers = [venue_with_menu("b", [("Entrees", "Filet", ["beef"], Decimal("55"))]), venue_with_menu("c", [("Entrees", "Sirloin", ["beef"], Decimal("35"))])]
        ribeye = next(r for r in api.dish_price_check(self.subject, peers)["dishes"] if r["name"] == "Ribeye")
        self.assertEqual((ribeye["basis"], ribeye["status"], ribeye["median"]), ("similar", "compared", Decimal("45")))


class PortionAndCutTests(TestCase):
    def test_generic_chicken_is_not_a_cut_and_very_different_weights_do_not_match(self):
        from apps.menu_analysis.services.dish_compare import _cut, _ounces, _portion_ok

        self.assertEqual(_cut("Chicken Marsala"), "")
        self.assertEqual(_cut("Boneless Ribeye"), "ribeye")
        self.assertEqual(_ounces("Tomahawk Ribeye", "32 oz bone-in"), 32.0)
        self.assertTrue(_portion_ok(12.0, 14.0))
        self.assertFalse(_portion_ok(12.0, 32.0))
        self.assertTrue(_portion_ok(None, 32.0))


class ClassGuardAndBurgerTests(TestCase):
    def test_a_pub_burger_matches_on_one_shared_meat_and_a_cheap_lunch_bite_is_not_a_price_comparison(self):
        for name, category in (("beef", "protein"), ("bacon", "protein")):
            Ingredient.objects.create(name=name, category=category)
        subject = venue_with_menu("subj", [("Specialty", "Prime Burger", ["beef", "bacon"], Decimal("22")), ("Entrees", "Prime Rib", ["beef"], Decimal("43"))])
        pub = venue_with_menu("pub", [("Burgers", "Pub Burger", ["beef"], Decimal("16")), ("Lunch", "Prime Rib Plate", ["beef"], Decimal("12"))])
        result = api.dish_price_check(subject, [pub])
        burger = next(r for r in result["dishes"] if r["name"] == "Prime Burger")
        rib = next(r for r in result["dishes"] if r["name"] == "Prime Rib")
        self.assertEqual((burger["status"], burger["median"]), ("compared", Decimal("16")))
        self.assertEqual(rib["status"], "not_enough_matches")  # $12 is under half of $43


class FormFromNameTests(TestCase):
    def test_the_dish_name_wins_over_the_menu_section(self):
        from apps.menu_analysis.services.dish_compare import _form

        self.assertEqual(_form("Buttermilk Fried Chicken", "Burgers & Sandwiches"), "fried")
        self.assertEqual(_form("Ribeye", "Burgers & Sandwiches"), "burger")  # nothing in the name: the section decides
