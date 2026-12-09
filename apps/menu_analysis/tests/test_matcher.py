from django.test import TestCase

from apps.menu_analysis.models import Ingredient, IngredientAlias
from apps.menu_analysis.seed import SEED, load_seed, parse
from apps.menu_analysis.services.matcher import build_lookup, find_matches, normalize, singular


def names(found):
    return [ingredient.name for ingredient in found]


class SeedTests(TestCase):
    def test_seed_loads_once_and_is_idempotent(self):
        first = load_seed()
        self.assertGreater(first, 200)
        self.assertEqual(load_seed(), 0)
        self.assertEqual(Ingredient.objects.count(), first)

    def test_every_parent_is_defined_and_allergens_are_known(self):
        known_allergens = {"milk", "egg", "fish", "shellfish", "tree_nut", "peanut", "wheat", "soy", "sesame"}
        defined = set()
        for block in SEED.values():
            for name, _, parent, allergens in parse(block):
                self.assertTrue(not parent or parent in defined, f"{name}: parent {parent} must be defined earlier")
                self.assertLessEqual(set(allergens), known_allergens, name)
                self.assertNotIn(name, defined, f"duplicate ingredient {name}")
                defined.add(name)

    def test_aliases_are_unique_and_do_not_shadow_ingredient_names(self):
        aliases, defined = [], set()
        for block in SEED.values():
            for name, alias_list, _, _ in parse(block):
                defined.add(name)
                aliases += alias_list
        self.assertEqual(len(aliases), len(set(aliases)), "an alias is listed twice")
        self.assertFalse(set(aliases) & defined, "an alias repeats an ingredient name")

    def test_parent_links_and_roll_up(self):
        load_seed()
        self.assertEqual(Ingredient.objects.get(name="dungeness crab").root.name, "crab")
        self.assertEqual(Ingredient.objects.get(name="red wine").parent.name, "wine")


class MatcherTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_seed()
        cls.lookup = build_lookup((i, [a.alias for a in i.aliases.all()]) for i in Ingredient.objects.prefetch_related("aliases"))

    def find(self, text):
        return names(find_matches(text, self.lookup))

    def test_normalize_and_singular(self):
        self.assertEqual(normalize("Jalapeño-Lime  Crema!"), "jalapeno lime crema")
        self.assertEqual([singular(w) for w in ("berries", "tomatoes", "peas", "hummus", "swiss", "glass")], ["berry", "tomato", "pea", "hummus", "swiss", "glass"])

    def test_plurals_and_aliases_match(self):
        self.assertEqual(self.find("Fish tacos with cilantro and limes"), ["fish", "cilantro", "lime"])
        self.assertEqual(self.find("Jumbo prawns"), ["shrimp"])

    def test_longest_phrase_wins(self):
        self.assertEqual(self.find("Dungeness crab and cream cheese dip"), ["dungeness crab", "cream cheese"])
        self.assertEqual(self.find("Cherry tomatoes"), ["tomato"])

    def test_each_ingredient_reported_once_in_order(self):
        self.assertEqual(self.find("Cheddar, bacon, cheddar"), ["cheddar", "bacon"])

    def test_negation_is_skipped(self):
        self.assertEqual(self.find("Salad, no onions, tomato"), ["tomato"])
        self.assertNotIn("onion", self.find("Salad without onions"))
        self.assertNotIn("cheese", self.find("Pizza, hold the cheese"))
        self.assertNotIn("egg", self.find("Egg free pancakes"))
        self.assertIn("onion", self.find("Caramelized onions"))

    def test_unknown_words_return_nothing(self):
        self.assertEqual(self.find("Chef's surprise"), [])
        self.assertEqual(self.find(""), [])
