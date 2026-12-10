import json
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.market_data.models import ExtractedMenu, MenuItem, Venue
from apps.menu_analysis.models import DishIngredient, DishResolution, Ingredient, IngredientAlias
from apps.menu_analysis.services import ai_resolve, resolve


class FakeAI:
    """Stands in for the gateway: answers from a function and counts calls."""

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def __call__(self, prompt):
        self.calls += 1
        return self.answer(json.loads(prompt))


def rec(item_id, *ingredients):
    return {"item_id": item_id, "ingredients": [
        {"name": n, "provenance": p, "evidence": e, "new_category": c, "parent": par} for n, p, e, c, par in ingredients]}


def reply(*records, aliases=()):
    return {"items": list(records), "term_aliases": [{"term": t, "ingredient": i} for t, i in aliases]}


class AIResolveTests(TestCase):
    def setUp(self):
        Ingredient.objects.create(name="shrimp", category="seafood")
        Ingredient.objects.create(name="crab", category="seafood")
        Ingredient.objects.create(name="dungeness crab", category="seafood", parent=Ingredient.objects.get(name="crab"))
        self.venue = Venue.objects.create(google_place_id="v1", name="V")
        menu = ExtractedMenu.objects.create(venue=self.venue, input_hash="h", status="complete")
        self.prawns = MenuItem.objects.create(menu=menu, name="Garlic Prawns", description="Jumbo prawns, house chili crisp", ingredients_explicit=[])
        self.gumbo = MenuItem.objects.create(menu=menu, name="Gumbo", description="Okra, andouille, house roux", ingredients_explicit=[])
        resolve.resolve_venue_menu(self.venue)

    def good(self, data):
        ids = {i["name"]: i["item_id"] for i in data["items"]}
        return reply(
            rec(ids["Garlic Prawns"], ("shrimp", "described", "Jumbo prawns", None, None), ("garlic", "inferred", None, None, None)),
            rec(ids["Gumbo"], ("okra", "described", "Okra", "produce", None), ("dungeness crab", "inferred", None, None, None),
                ("crab", "inferred", None, None, None)),
            aliases=[("jumbo prawns", "shrimp")])

    def test_pending_and_plan(self):
        pending = {i.name for i in ai_resolve.pending_items(self.venue)}
        self.assertIn("Garlic Prawns", pending)
        info = ai_resolve.plan(self.venue, batch_size=1)
        self.assertEqual(info["planned_ai_calls"], info["items_needing_ai"])

    def test_applies_validated_links_and_creates_ingredient_and_alias(self):
        fake = FakeAI(self.good)
        totals = ai_resolve.resolve_with_ai(self.venue, caller=fake)
        self.assertEqual(fake.calls, 1)
        links = {l.ingredient.name: l for l in DishIngredient.objects.filter(venue_item=self.prawns)}
        self.assertEqual(links["shrimp"].resolved_by, "ai")
        self.assertEqual(links["shrimp"].provenance, "described")
        self.assertEqual(links["garlic"].provenance if "garlic" in links else "inferred", "inferred")
        okra = Ingredient.objects.get(name="okra")
        self.assertEqual((okra.source, okra.category), ("ai", "produce"))
        self.assertTrue(IngredientAlias.objects.filter(alias="jumbo prawns", ingredient__name="shrimp").exists())
        gumbo = {l.ingredient.name for l in DishIngredient.objects.filter(venue_item=self.gumbo)}
        self.assertNotIn("crab", gumbo)  # ancestor of dungeness crab is dropped
        self.assertGreaterEqual(totals["new_ingredients"], 1)

    def test_unchanged_items_are_never_sent_twice(self):
        ai_resolve.resolve_with_ai(self.venue, caller=FakeAI(self.good))
        again = FakeAI(self.good)
        ai_resolve.resolve_with_ai(self.venue, caller=again)
        self.assertEqual(again.calls, 0)
        resolve.resolve_venue_menu(self.venue)  # code step re-run does not reopen them
        self.assertEqual(ai_resolve.plan(self.venue)["planned_ai_calls"], 0)

    def test_changed_text_is_pending_again(self):
        ai_resolve.resolve_with_ai(self.venue, caller=FakeAI(self.good))
        self.prawns.description = "Secret glaze only"
        self.prawns.save()
        resolve.resolve_venue_menu(self.venue)
        self.assertEqual([i.name for i in ai_resolve.pending_items(self.venue)], ["Garlic Prawns"])

    def test_evidence_must_be_verbatim_and_junk_dropped(self):
        def bad(data):
            ids = {i["name"]: i["item_id"] for i in data["items"]}
            return reply(
                rec(ids["Garlic Prawns"], ("shrimp", "described", "made up quote", None, None), ("unknown", "inferred", None, None, None)),
                rec(ids["Gumbo"]))
        ai_resolve.resolve_with_ai(self.venue, caller=FakeAI(bad))
        self.assertFalse(DishIngredient.objects.filter(venue_item=self.prawns, resolved_by="ai").exists())

    def test_structural_errors_save_nothing(self):
        def missing(data):
            return reply(rec(data["items"][0]["item_id"]))
        with self.assertRaises(ai_resolve.MenuIngredientError):
            ai_resolve.resolve_with_ai(self.venue, caller=FakeAI(missing))
        self.assertFalse(DishIngredient.objects.filter(resolved_by="ai").exists())
        def unknown(data):
            return reply(rec("999999", ("shrimp", "inferred", None, None, None)))
        with self.assertRaises(ai_resolve.MenuIngredientError):
            ai_resolve.resolve_with_ai(self.venue, caller=FakeAI(unknown))

    def test_alias_requires_term_in_item_text(self):
        def sneaky(data):
            r = self.good(data)
            r["term_aliases"] = [{"term": "langoustine", "ingredient": "shrimp"}]
            return r
        ai_resolve.resolve_with_ai(self.venue, caller=FakeAI(sneaky))
        self.assertFalse(IngredientAlias.objects.filter(alias="langoustine").exists())

    @override_settings(MENU_ANALYSIS_MAX_AI_CALLS=1, MENU_ANALYSIS_BATCH_SIZE=1)
    def test_cap_refuses_before_any_call(self):
        fake = FakeAI(self.good)
        with self.assertRaises(ai_resolve.MenuAICapExceeded):
            ai_resolve.resolve_with_ai(self.venue, caller=fake)
        self.assertEqual(fake.calls, 0)


class AICommandTests(TestCase):
    def test_dry_run_with_ai_plans_without_calling(self):
        venue = Venue.objects.create(google_place_id="v2", name="V2")
        menu = ExtractedMenu.objects.create(venue=venue, input_hash="h", status="complete")
        MenuItem.objects.create(menu=menu, name="Mystery", description="", ingredients_explicit=[])
        out = StringIO()
        call_command("analyze_menus", venue="v2", dry_run=True, ai=True, stdout=out)
        data = json.loads(out.getvalue())
        self.assertEqual(data["ai"]["planned_ai_calls"], 1)
        self.assertFalse(DishResolution.objects.exists())
