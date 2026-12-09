import json
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Organization
from apps.competitive_analysis.models import Menu as OwnerMenu
from apps.competitive_analysis.models import MenuItem as OwnerItem
from apps.market_data.models import ExtractedMenu, MenuItem, Venue
from apps.menu_analysis.models import DishIngredient, DishResolution, Ingredient
from apps.menu_analysis.services import resolve


def make_menu(venue, items, status="complete"):
    menu = ExtractedMenu.objects.create(venue=venue, input_hash="h", status=status)
    for name, description, listed in items:
        MenuItem.objects.create(menu=menu, name=name, description=description, ingredients_explicit=listed)
    return menu


class ResolveTests(TestCase):
    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="v1", name="Venue")
        make_menu(self.venue, [
            ("Crab Cakes", "Served with lemon aioli", ["dungeness crab", "panko", "chef's secret"]),
            ("Mystery Plate", "", []),
            ("Garden Salad", "Romaine, no onions, tomato", []),
        ])

    def by_name(self, name):
        item = MenuItem.objects.get(name=name)
        return {link.ingredient.name: link for link in DishIngredient.objects.filter(venue_item=item)}

    def test_listed_and_described_links_with_evidence(self):
        counts = resolve.resolve_venue_menu(self.venue)
        links = self.by_name("Crab Cakes")
        self.assertEqual(set(links), {"dungeness crab", "breadcrumb", "lemon", "mayonnaise"})
        self.assertEqual(links["dungeness crab"].provenance, "listed")
        self.assertEqual(links["lemon"].provenance, "described")
        self.assertEqual(links["lemon"].evidence, "Served with lemon aioli")
        self.assertEqual(links["dungeness crab"].role, "main")
        self.assertEqual(links["mayonnaise"].role, "sauce")
        self.assertEqual((counts["matched"], counts["partial"], counts["unresolved"]), (1, 1, 1))

    def test_partial_and_unresolved_are_recorded_with_terms(self):
        resolve.resolve_venue_menu(self.venue)
        crab = DishResolution.objects.get(venue_item__name="Crab Cakes")
        self.assertEqual((crab.status, crab.unresolved_terms), ("partial", ["chef's secret"]))
        self.assertEqual(DishResolution.objects.get(venue_item__name="Mystery Plate").status, "unresolved")
        salad = self.by_name("Garden Salad")
        self.assertEqual(set(salad), {"romaine", "tomato"})

    def test_dry_run_saves_nothing(self):
        counts = resolve.resolve_venue_menu(self.venue, save=False)
        self.assertEqual(counts["items"], 3)
        self.assertEqual((DishIngredient.objects.count(), DishResolution.objects.count()), (0, 0))

    def test_matched_items_are_not_redone_but_unresolved_are_retried(self):
        resolve.resolve_venue_menu(self.venue)
        item = MenuItem.objects.get(name="Garden Salad")
        DishResolution.objects.filter(venue_item=item).update(status="matched")
        again = resolve.resolve_venue_menu(self.venue)
        self.assertEqual(again["unchanged"], 1)

    def test_changed_text_replaces_old_links_without_duplicates(self):
        resolve.resolve_venue_menu(self.venue)
        item = MenuItem.objects.get(name="Garden Salad")
        DishResolution.objects.filter(venue_item=item).update(status="matched")
        item.description = "Kale and carrot"
        item.save()
        resolve.resolve_venue_menu(self.venue)
        self.assertEqual(set(self.by_name("Garden Salad")), {"kale", "carrot"})

    def test_vocabulary_growth_resolves_a_previously_unresolved_item(self):
        resolve.resolve_venue_menu(self.venue)
        MenuItem.objects.filter(name="Mystery Plate").update(description="Plated with sumac")
        self.assertEqual(DishResolution.objects.get(venue_item__name="Mystery Plate").status, "unresolved")
        Ingredient.objects.create(name="sumac", category="herb_spice", source="staff")
        resolve.resolve_venue_menu(self.venue)
        self.assertEqual(set(self.by_name("Mystery Plate")), {"sumac"})

    def test_venue_without_a_usable_menu_returns_none(self):
        other = Venue.objects.create(google_place_id="v2", name="Other")
        self.assertIsNone(resolve.resolve_venue_menu(other))
        make_menu(other, [("X", "", [])], status="failed")
        self.assertIsNone(resolve.resolve_venue_menu(other))

    def test_owner_menu_items_resolve_too(self):
        org = Organization.objects.create(name="Org", slug="org")
        from apps.restaurants.models import Restaurant
        restaurant = Restaurant.objects.create(organization=org, name="Mine")
        menu = OwnerMenu.objects.create(restaurant=restaurant, observed_at=timezone.now())
        item = OwnerItem.objects.create(menu=menu, original_name="Fish Tacos", description="With cabbage slaw", protein="cod")
        resolve.resolve_owner_menu(self.venue, menu)
        links = {l.ingredient.name: l.provenance for l in DishIngredient.objects.filter(owner_item=item)}
        self.assertEqual(links, {"cod": "listed", "cabbage": "described"})  # "fish" is dropped: cod already implies it

    def test_a_link_must_point_at_exactly_one_item(self):
        ingredient = Ingredient.objects.create(name="x-test", category="other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            DishIngredient.objects.create(venue=self.venue, ingredient=ingredient, provenance="listed")


class CommandTests(TestCase):
    def test_command_output_and_errors(self):
        venue = Venue.objects.create(google_place_id="v1", name="Venue")
        make_menu(venue, [("Fries", "", ["potato"])])
        out = StringIO()
        call_command("analyze_menus", venue="v1", dry_run=True, stdout=out)
        data = json.loads(out.getvalue())
        self.assertEqual((data["saved"], data["matched"]), (False, 1))
        self.assertEqual(DishIngredient.objects.count(), 0)
        with self.assertRaises(CommandError):
            call_command("analyze_menus", venue="nope")
        empty = Venue.objects.create(google_place_id="v3", name="Empty")
        with self.assertRaises(CommandError):
            call_command("analyze_menus", venue=empty.google_place_id)
