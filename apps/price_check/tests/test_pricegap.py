from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings

from apps.market_data.models import CompetitorChoice, Venue
from apps.price_check import owner
from apps.price_check.models import DishQuery
from apps.price_check.tests.test_owner import menu_for, owner_with_venue
from apps.workspace.tests import make_owner

DISH = {"MAX_INPUT_TOKENS": 120000, "MAX_OUTPUT_TOKENS": 1000, "REASONING": "low", "MAX_PER_DAY": 10, "TIMEOUT": 10, "DISPATCH": "inline", "MAX_MILES": 20}


@override_settings(STAFF_ONLY_TOOLS=True)
class OneProductTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.client.force_login(self.user)

    def test_owner_sees_only_pricegap(self):
        self.assertRedirects(self.client.get("/app/"), "/app/price-check/", fetch_redirect_response=False)
        page = self.client.get("/app/price-check/").content.decode()
        for name in ("Competitive Analysis", "PriceWatcher", "Menu Analysis", "Generate Specials", "Track Links", "Delivery Menu Autopilot"):
            self.assertNotIn(name, page)
        self.assertIn("My Menu", page)
        self.assertNotIn("Data check", page)

    def test_my_restaurant_data_check_only_lists_what_pricegap_reads(self):
        page = self.client.get("/app/restaurant/").content.decode()
        for gone in ("Run analysis", "Get more reviews", "National food trends", "Local research", "Nearby restaurants"):
            self.assertNotIn(gone, page)
        self.assertIn("Google listing", page)
        self.assertIn("Menu", page)

    def test_the_other_tools_are_hidden_from_owners(self):
        for path in ("/app/specials/", "/app/delivery/", "/app/competitive-analysis/", "/app/links/", "/app/tools/menu/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertEqual(self.client.get("/app/price-check/").status_code, 200)
        self.assertEqual(self.client.get("/app/menu/").status_code, 200)

    def test_account_pages_stay_focused_on_pricegap(self):
        for path in ("restaurant", "settings", "menu", "monitoring", "subscription", "price-check"):
            page = self.client.get(f"/app/{path}/")
            self.assertContains(page, "PriceGap")
            for retired in ("every tool", "special drafts", "delivery plans", "/app/specials/", "/app/links/", "/app/delivery/"):
                self.assertNotContains(page, retired)

    def test_staff_still_see_everything(self):
        self.user.is_staff = True
        self.user.save()
        page = self.client.get("/app/").content.decode()
        self.assertIn("Generate Specials", page)
        self.assertEqual(self.client.get("/app/specials/").status_code, 200)

    def test_data_check_lives_on_my_restaurant_and_subscription_page_is_honest(self):
        self.assertContains(self.client.get("/app/restaurant/"), "Data check")
        page = self.client.get("/app/subscription/")
        self.assertContains(page, "not being charged")
        self.assertContains(page, "$39")
        self.assertContains(page, "$29")
        self.assertContains(page, "Not on sale yet")

    def test_onboarding_has_no_tool_picker_for_owners(self):
        self.restaurant.delete()
        owner2, restaurant2 = make_owner("two@example.com", "Two")
        self.client.force_login(owner2)
        response = self.client.post("/app/onboarding/tools/", {"skip": "1"})
        self.assertRedirects(response, "/app/price-check/", fetch_redirect_response=False)


class LandingTests(TestCase):
    def test_home_page_is_the_pricegap_page_and_honest_about_price_and_monitoring(self):
        page = self.client.get("/")
        self.assertContains(page, "PriceGap")
        self.assertContains(page, "$39")
        self.assertContains(page, "$29")
        self.assertContains(page, "a month")
        self.assertContains(page, "Coming soon")
        self.assertContains(page, "made-up")
        self.assertContains(page, "Example map")  # the map is drawn, not live
        self.assertRedirects(self.client.get("/pricegap/"), "/", status_code=301, fetch_redirect_response=False)

    @override_settings(STAFF_ONLY_TOOLS=True)
    def test_pages_for_the_other_tools_are_hidden(self):
        for path in ("/tools/delivery-menu-autopilot/", "/tools/generate-specials/", "/sample-report/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertRedirects(self.client.get("/free-tools/"), "/tools/restaurant-competitive-analysis/", status_code=301, fetch_redirect_response=False)
        sitemap = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("/tools/restaurant-competitive-analysis/", sitemap)
        for gone in ("/tools/generate-specials/", "/tools/delivery-menu-autopilot/", "/free-tools/", "sample-report"):
            self.assertNotIn(gone, sitemap)
        home = self.client.get("/").content.decode()
        self.assertNotIn("Generate Specials", home)
        self.assertNotIn("Delivery Menu Autopilot", home)


@override_settings(PRICE_CHECK_DISH_QUERY=DISH)
class DishEndpointTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        menu_for(self.venue, [("Burger", 18)])
        for i, price in enumerate((14, 16, 18)):
            v = Venue.objects.create(google_place_id=f"r{i}", name=f"Rival {i}", latitude=Decimal("48.43"), longitude=Decimal("-122.34"))
            menu_for(v, [("Cod Sandwich", price)])
            CompetitorChoice.objects.create(restaurant=self.restaurant, venue=v, choice="include")
        self.client.force_login(self.user)
        self.answer = {"matches": [{"row": f"V{i}.1", "match": "exact", "reason": "cod"} for i in (1, 2, 3)], "note": ""}

    def start(self):
        gateway = mock.Mock()
        gateway.generate.return_value = {"structured_output": self.answer, "request_id": "r", "estimated_cost_usd": "0.004"}
        with mock.patch("apps.price_check.dish_find.AIGateway", return_value=gateway):
            return self.client.post("/app/price-check/dish/", {"query": "fish sandwich"}).json()

    def test_search_returns_the_prices_and_a_remove_button(self):
        data = self.start()
        self.assertEqual(data["status"], "complete")
        self.assertIn("$16", data["html"])
        self.assertIn("pd-remove", data["html"])
        self.assertIn("not a price recommendation", data["html"])

    def test_owner_can_remove_a_suggestion_and_place_a_price(self):
        data = self.start()
        record = DishQuery.objects.get()
        removed = self.client.post(f"/app/price-check/dish/{record.pk}/remove/", {"row": "V3.1"}).json()
        self.assertNotIn("Rival 2", removed["html"])
        again = self.client.get(f"/app/price-check/dish/{record.pk}/?price=30").json()
        self.assertIn("above", again["html"])

    def test_another_restaurant_cannot_read_a_search(self):
        self.start()
        record = DishQuery.objects.get()
        other, _ = make_owner("other@example.com", "Other")
        self.client.force_login(other)
        self.assertEqual(self.client.get(f"/app/price-check/dish/{record.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"/app/price-check/dish/{record.pk}/remove/", {"row": "V1.1"}).status_code, 404)

    def test_empty_words_are_refused(self):
        response = self.client.post("/app/price-check/dish/", {"query": ""})
        self.assertEqual(response.status_code, 400)


@override_settings(PRICE_CHECK_REPORT_CACHE_SECONDS=600, CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pg-test"}})
class ReportCacheTests(TestCase):
    def test_the_comparison_is_worked_out_once_until_something_changes(self):
        from django.core.cache import cache

        cache.clear()
        user, restaurant, venue = owner_with_venue()
        menu_for(venue, [("Burger", 18)])
        with mock.patch("apps.price_check.services.comparison", return_value=None) as comparison:
            owner.report(restaurant)
            owner.report(restaurant)
            self.assertEqual(comparison.call_count, 1)
            menu_for(Venue.objects.create(google_place_id="new", name="New"), [("Burger", 20)])  # a new menu changes the fingerprint
            owner.report(restaurant)
            self.assertEqual(comparison.call_count, 2)
        cache.clear()

    def test_polling_does_not_compare_menus(self):
        user, restaurant, venue = owner_with_venue()
        with mock.patch("apps.price_check.services.comparison") as comparison:
            self.client.force_login(user)
            self.assertEqual(self.client.get("/app/price-check/status/").status_code, 200)
            comparison.assert_not_called()


class GetStartedTests(TestCase):
    def test_owner_who_finished_onboarding_is_not_told_to_finish_setup_again(self):
        """The shared Venue is only linked when a check starts, so a Google-linked restaurant used to look 'not set up'."""
        from apps.restaurants.models import ExternalBusinessIdentity
        from django.utils import timezone

        user, restaurant = make_owner("new@example.com", "Fresh Cafe")
        ExternalBusinessIdentity.objects.create(restaurant=restaurant, provider="google_places", external_id="ChIJfresh12345", selected_at=timezone.now())
        self.assertIsNone(restaurant.venue)
        self.client.force_login(user)
        page = self.client.get("/app/price-check/").content.decode()
        self.assertIn("Check my prices", page)
        self.assertNotIn("Finish setting up", page)
        restaurant.refresh_from_db()
        self.assertIsNotNone(restaurant.venue)

    def test_a_restaurant_entered_by_hand_gets_a_get_started_card_that_goes_to_the_google_search(self):
        user, restaurant = make_owner("hand@example.com", "Hand Made")
        self.client.force_login(user)
        page = self.client.get("/app/price-check/").content.decode()
        self.assertIn("Connect your restaurant", page)
        self.assertIn("/app/onboarding/?relink=1", page)
        self.assertNotIn("Am I Priced Right", page)

    def test_relink_shows_the_find_step_for_a_hand_entered_restaurant_only(self):
        user, restaurant = make_owner("hand2@example.com", "Hand Two")
        self.client.force_login(user)
        self.assertContains(self.client.get("/app/onboarding/?relink=1"), "Find your restaurant.")
        self.assertRedirects(self.client.get("/app/onboarding/"), "/app/", fetch_redirect_response=False)

    def test_confirm_links_the_google_place_to_the_existing_restaurant(self):
        import json

        user, restaurant = make_owner("hand3@example.com", "Hand Three")
        self.client.force_login(user)
        session = self.client.session
        session["places_suggestions"] = {"ChIJhandthree99": {"name": "Hand Three", "address": "1 Main St"}}
        session.save()
        response = self.client.post("/app/onboarding/places/confirm/", data=json.dumps({"place_id": "ChIJhandthree99"}), content_type="application/json")
        self.assertEqual(response.json()["ok"], True)
        self.assertTrue(restaurant.external_identities.filter(provider="google_places", external_id="ChIJhandthree99").exists())

    def test_overview_card_says_get_started_until_a_check_has_finished(self):
        user, restaurant, venue = owner_with_venue("card@example.com", "Card Cafe", place_id="card1")
        self.client.force_login(user)
        card = self.client.get("/app/").content.decode()
        self.assertIn("Get started", card)
        from apps.market_data.models import AcquisitionRun

        AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=venue, kind="price", status="complete")
        self.assertIn("Open PriceGap", self.client.get("/app/").content.decode())

    def test_two_prices_and_what_happens_next(self):
        user, restaurant, _ = owner_with_venue("pay@example.com", "Pay Cafe", place_id="pay1")
        self.client.force_login(user)
        page = self.client.get("/app/subscription/").content.decode()
        self.assertEqual(page.count("$39"), 1)
        self.assertEqual(page.count("$29"), 1)
        self.assertNotIn("$20", page)
        self.assertIn("What happens after you pay", page)
        home = self.client.get("/").content.decode()
        self.assertNotIn("$20", home)
        self.assertIn("Is this going to tell me what to charge?", home)

    def test_login_and_signup_talk_about_pricegap(self):
        self.assertContains(self.client.get("/login/"), "Welcome back.")
        self.assertContains(self.client.get("/signup/"), "See where your menu prices sit.")
        self.assertNotContains(self.client.get("/login/"), "restaurant intelligence")
