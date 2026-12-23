from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.accounts.models import OrganizationMembership, User
from apps.market_data.models import CompetitorChoice, ExtractedMenu, MenuItem, Venue, VenueReview
from apps.price_check import dish_find, dish_insights
from apps.price_check.models import DishQuery
from apps.price_check.tests.test_price_check import make_restaurant

INLINE = {"MAX_INPUT_TOKENS": 120000, "MAX_OUTPUT_TOKENS": 1000, "REASONING": "low", "MAX_PER_DAY": 2, "TIMEOUT": 10, "DISPATCH": "inline"}


@override_settings(PRICE_CHECK_DISH_QUERY=INLINE)
class DishFindTests(TestCase):
    def setUp(self):
        self.subject = Venue.objects.create(google_place_id="subj", name="Subject", city="Mount Vernon", latitude=48.42, longitude=-122.33)
        self.restaurant = make_restaurant(self.subject)
        own = ExtractedMenu.objects.create(venue=self.subject, input_hash="s", status="complete")
        MenuItem.objects.create(menu=own, name="Burger", category="Mains", price_min=Decimal("18"), price_text="$18")
        menus = {"a": [("Cod Sandwich", "14"), ("Fish & Chips", "19")], "b": [("Fish Po'Boy", "16")], "c": [("Halibut Burger", "15")], "d": [("Cod Sandwich", "60"), ("House Wine", "9")]}
        for place, items in menus.items():
            rival = Venue.objects.create(google_place_id=place, name=f"Rival {place}", city="Bow", latitude=48.43, longitude=-122.34)
            menu = ExtractedMenu.objects.create(venue=rival, input_hash=place, status="complete")
            for name, price in items:
                MenuItem.objects.create(menu=menu, name=name, category="Wine" if "Wine" in name else "Mains", price_min=Decimal(price), price_text=f"${price}")
            CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")
        far = Venue.objects.create(google_place_id="far", name="Far Away", city="Seattle", latitude=47.6, longitude=-122.33)
        MenuItem.objects.create(menu=ExtractedMenu.objects.create(venue=far, input_hash="far", status="complete"), name="Cod Sandwich", category="Mains", price_min=Decimal("17"), price_text="$17")
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=far, choice="include")
        MenuItem.objects.create(menu=ExtractedMenu.objects.get(venue__google_place_id="a"), name="Soup", category="Starters")  # no price: not shown to the model

    ANSWER = {"matches": [
        {"row": "V1.1", "match": "exact", "reason": "cod sandwich"}, {"row": "V1.2", "match": "similar", "reason": "plate, not a sandwich"},
        {"row": "V2.1", "match": "exact", "reason": "po'boy"}, {"row": "V3.1", "match": "similar", "reason": "burger"},
        {"row": "V4.1", "match": "exact", "reason": "cod sandwich"}, {"row": "V9.9", "match": "exact", "reason": "made up"},
        {"row": "S.1", "match": "exact", "reason": "own row"}], "note": ""}

    def gateway(self):
        gateway = mock.Mock()
        gateway.generate.return_value = {"structured_output": self.ANSWER, "request_id": "r1", "estimated_cost_usd": "0.004"}
        return gateway

    def test_model_only_sees_rival_rows_with_prices_and_the_query_comes_last(self):
        prompt = dish_find.full_prompt(self.restaurant, "fish sandwich")
        self.assertNotIn("YOUR RESTAURANT", prompt)
        self.assertNotIn("| $18", prompt)  # the owner's own dish
        self.assertNotIn("House Wine", prompt)
        self.assertNotIn("Soup", prompt)
        self.assertIn("Cod Sandwich", prompt)
        self.assertLess(prompt.index("Cod Sandwich"), prompt.index("fish sandwich"))

    def test_restaurants_over_20_miles_away_are_never_sent_or_shown(self):
        self.assertNotIn("Far Away", dish_find.full_prompt(self.restaurant, "fish sandwich"))
        answer = {"matches": [{"row": "V5.1", "match": "exact", "reason": "far"}], "note": ""}
        self.assertEqual(dish_find.result(self.restaurant, answer)["peers"], 0)

    def test_owner_removed_rows_are_left_out(self):
        data = dish_find.result(self.restaurant, self.ANSWER, exclude=["V1.1"])
        self.assertNotIn("Rival a", {p["venue_name"] for p in data["places"] if p["dish"] == "Cod Sandwich"})

    def test_code_prices_the_picks_one_per_rival_and_flags_the_outlier(self):
        data = dish_find.result(self.restaurant, self.ANSWER)
        by_name = {p["venue_name"]: p for p in data["places"]}
        self.assertEqual(by_name["Rival a"]["price"], Decimal("14.00"))  # the exact match, not the $19 plate
        self.assertTrue(by_name["Rival d"]["outlier"])
        self.assertEqual((data["peers"], data["low"], data["high"], data["median"]), (3, Decimal("14.00"), Decimal("16.00"), Decimal("15.00")))
        self.assertEqual({reason for _, reason in data["dropped"]}, {"row not found"})  # V9.9 and the owner's own S.1
        self.assertEqual(data["basis"], "exact")

    def test_related_dishes_count_only_when_close_matches_are_few(self):
        def answer(*rows):
            return {"matches": [{"row": r, "match": k, "reason": "x"} for r, k in rows], "note": ""}

        few = dish_find.result(self.restaurant, answer(("V1.1", "exact"), ("V2.1", "related")))
        self.assertEqual((few["includes_related"], few["peers"], few["median"]), (True, 2, Decimal("15.00")))
        enough = dish_find.result(self.restaurant, answer(("V1.1", "exact"), ("V2.1", "exact"), ("V3.1", "similar"), ("V4.1", "related")))
        self.assertEqual((enough["includes_related"], enough["peers"], [p["counted"] for p in enough["places"]]), (False, 3, [True, True, True, False]))

    def test_new_dish_page_shows_a_saved_search_to_its_owner_only(self):
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=self.gateway()):
            record, _ = dish_find.start(self.restaurant, "fish sandwich")
        user = User.objects.create_user(username="nd", email="nd@example.com", password="pw-123456789")
        OrganizationMembership.objects.create(user=user, organization=self.restaurant.organization, role="owner")
        self.client.force_login(user)
        page = self.client.get(f"/app/price-check/new-dish/?show={record.pk}")
        self.assertContains(page, "How nearby menus put it")
        self.assertContains(page, "Rival a")
        from apps.price_check.tests.test_owner import owner_with_venue

        other, _, _ = owner_with_venue("x@example.com", "Elsewhere", place_id="elsewhere")
        self.client.force_login(other)
        self.assertNotContains(self.client.get(f"/app/price-check/new-dish/?show={record.pk}"), "Rival a")

    def test_the_page_shows_the_owners_menu_around_it_what_guests_said_and_the_history(self):
        VenueReview.objects.create(venue=Venue.objects.get(google_place_id="a"), external_id="r", rating=5, text="Loved it. The cod sandwich was huge.")
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=self.gateway()):
            record, _ = dish_find.start(self.restaurant, "cod sandwich")
        page = dish_insights.page(self.restaurant, record)
        self.assertEqual((page["extra"]["menus_read"], len(page["data"]["places"])), (4, 4))
        self.assertEqual([(r["name"], r.get("new", False)) for r in page["extra"]["ladder"]], [("Burger", False), ("cod sandwich", True)])
        self.assertEqual([(p["venue_name"], p["quote"]["text"]) for p in page["data"]["places"] if p["quote"]], [("Rival a", "The cod sandwich was huge.")])
        self.assertEqual([(h["record"].pk, h["found"]) for h in dish_insights.history(self.restaurant)], [(record.pk, 4)])

    def test_a_dessert_is_set_among_desserts_never_entrees(self):
        MenuItem.objects.create(menu=ExtractedMenu.objects.get(venue=self.subject), name="Pie", category="Desserts", price_min=Decimal("8"), price_text="$8")
        MenuItem.objects.filter(menu__venue__google_place_id="a", name="Cod Sandwich").update(category="Desserts")
        record = DishQuery.objects.create(restaurant=self.restaurant, text="Sundae", input_hash="x", status="complete",
                                          answer={"matches": [{"row": "V1.1", "match": "exact", "reason": "x"}]})
        extra = dish_insights.page(self.restaurant, record)["extra"]
        names = [r["name"] for r in extra["ladder"]]
        self.assertEqual((extra["course"], sorted(names)), ("desserts", ["Pie", "Sundae"]))

    def test_a_price_being_considered_is_only_placed(self):
        self.assertEqual(dish_find.result(self.restaurant, self.ANSWER, "22")["position"], "above")
        self.assertEqual(dish_find.result(self.restaurant, self.ANSWER, "15")["position"], "in_line")
        self.assertIsNone(dish_find.result(self.restaurant, self.ANSWER)["position"])

    def test_no_picks_gives_an_empty_result(self):
        data = dish_find.result(self.restaurant, {"matches": [], "note": "nothing"})
        self.assertEqual((data["peers"], data["median"]), (0, None))

    def test_dry_run_plan_makes_no_call_and_run_saves_then_reuses(self):
        info = dish_find.plan(self.restaurant, "fish sandwich")
        self.assertEqual((info["calls"], info["rival_rows"], info["reuses_saved_answer"]), (1, 5, False))
        gateway = self.gateway()
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=gateway):
            record, _ = dish_find.start(self.restaurant, "Fish  Sandwich")
            again, reason = dish_find.start(self.restaurant, "fish sandwich")
        self.assertEqual(gateway.generate.call_count, 1)
        self.assertEqual((record.status, again.pk), ("complete", record.pk))
        self.assertIn("Reused", reason)
        self.assertEqual(DishQuery.objects.count(), 1)

    def test_refusals(self):
        self.assertIsNone(dish_find.start(self.restaurant, "")[0])
        lonely = make_restaurant(Venue.objects.create(google_place_id="lonely", name="Lonely", city="X"))
        self.assertEqual(dish_find.start(lonely, "fish sandwich")[1], "No rival menus have been read yet.")
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=self.gateway()):
            dish_find.start(self.restaurant, "fish sandwich")
            dish_find.start(self.restaurant, "burger")
            record, reason = dish_find.start(self.restaurant, "pasta")
        self.assertIsNone(record)
        self.assertIn("daily limit", reason)

    def test_a_failed_call_is_kept_with_its_error(self):
        gateway = mock.Mock()
        gateway.generate.side_effect = RuntimeError("boom")
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=gateway):
            record, _ = dish_find.start(self.restaurant, "fish sandwich")
        record.refresh_from_db()
        self.assertEqual(record.status, "failed")
        self.assertIn("boom", record.error)

    def test_command_dry_run_then_show(self):
        out = StringIO()
        call_command("price_dish", "--restaurant", str(self.restaurant.pk), "--query", "fish sandwich", stdout=out)
        self.assertIn("Dry run only", out.getvalue())
        self.assertEqual(DishQuery.objects.count(), 0)
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=self.gateway()):
            out = StringIO()
            call_command("price_dish", "--restaurant", str(self.restaurant.pk), "--query", "fish sandwich", "--run", "--price", "22", stdout=out)
        self.assertIn("median $15.00", out.getvalue())
        self.assertIn("would sit above", out.getvalue())
        from apps.ops_console.views import price_dish

        shown = price_dish({"restaurant_id": self.restaurant.pk, "show": DishQuery.objects.get().pk})
        self.assertEqual(shown["median"], "15.00")
        self.assertTrue(price_dish({"restaurant_id": self.restaurant.pk, "query": "fish sandwich"})["dry_run"])
