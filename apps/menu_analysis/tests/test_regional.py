from datetime import date

from django.test import TestCase

from apps.market_data.models import ExtractedMenu, MenuItem, Region, RegionalFinding, RegionalProfile, Venue
from apps.menu_analysis.api import dish_ingredients, ingredient_finder
from apps.menu_analysis.models import Ingredient
from apps.menu_analysis.services import resolve
from apps.menu_analysis.services.regional import regional_numbers


def venue(place, items):
    v = Venue.objects.create(google_place_id=place, name=place, city="La Conner", region="WA", country_code="US")
    menu = ExtractedMenu.objects.create(venue=v, input_hash=place, status="complete")
    for name, desc, tags in items:
        MenuItem.objects.create(menu=menu, name=name, description=desc, tags=tags)
    return v


class RegionalTests(TestCase):
    def setUp(self):
        Ingredient.objects.create(name="oyster", category="seafood")
        region = Region.objects.create(city="La Conner", region="WA", country_code="US")
        profile = RegionalProfile.objects.create(region=region)
        def finding(pos, section, title, dishes, basis="sourced", months=None, detail=""):
            RegionalFinding.objects.create(profile=profile, position=pos, section=section, title=title, dishes=dishes, basis=basis, months=months or [], detail=detail)
        finding(1, "local_ingredient", "Samish Bay oysters", ["oyster", "samish bay"], months=[12])
        finding(2, "local_ingredient", "Skagit tulips", ["tulip"], months=[4])
        finding(3, "local_favorite", "Chowder", ["clam chowder"], basis="inferred")
        finding(4, "culinary_style", "Seafood forward", [], detail="Known for oysters and shellfish")
        self.subject = venue("s", [("Oyster Shooter", "", ["shellfish"]), ("Burger", "", [])])
        self.rivals = [venue("r1", [("Oysters Rockefeller", "", ["shellfish"]), ("Clam Chowder", "", [])]), venue("r2", [("Fries", "", [])])]

    def test_dish_ingredients_and_finder(self):
        resolve.resolve_venue_menu(self.subject)
        self.assertEqual(dish_ingredients(self.subject)["oyster shooter"], ["oyster"])
        self.assertEqual(ingredient_finder()("grilled oysters"), ["oyster"])

    def test_identity_gaps_and_seasonality(self):
        out = regional_numbers(self.subject, self.rivals, today=date(2026, 12, 10))
        self.assertTrue(out["available"])
        ident = out["identity"]
        self.assertEqual(ident["subject_local_share"], 0.5)
        self.assertTrue(ident["partly_inferred"])
        self.assertEqual(ident["competitor_median_local_share"], 0.5)
        self.assertEqual(ident["competitor_median_sourced_only"], 0.25)  # r1's chowder is an inferred term
        rows = {r["title"]: r for r in out["local_terms"]}
        self.assertEqual(rows["Samish Bay oysters"]["gap"], "listed_by_you_and_others")
        self.assertTrue(rows["Samish Bay oysters"]["in_season_now"])
        self.assertEqual(rows["Skagit tulips"]["gap"], "nobody_lists_it")
        self.assertEqual(rows["Skagit tulips"]["seasonal_note"], None)  # tulips are April, not December
        self.assertEqual(rows["Chowder"]["gap"], "competitors_list_it_you_do_not")
        self.assertEqual(rows["Chowder"]["basis"], "inferred")

    def test_style_fit_uses_tags_and_marks_untagged_unknown(self):
        ExtractedMenu.objects.filter(venue=self.subject).update(tags_version=1)
        out = regional_numbers(self.subject, self.rivals, today=date(2026, 12, 10))
        tag = next(t for t in out["style_fit"]["tags"] if t["tag"] == "shellfish")
        self.assertEqual(tag["subject_share"], 0.5)
        self.assertEqual(tag["area_findings_pointing_at_it"], 1)
        self.assertEqual(out["style_fit"]["competitors_tagged"], 0)  # r1 and r2 menus are not fully tagged

    def test_no_profile_is_unavailable(self):
        other = Venue.objects.create(google_place_id="x", name="x", city="Elsewhere")
        self.assertFalse(regional_numbers(other, [])["available"])
