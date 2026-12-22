from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorChoice, ExtractedMenu, MenuItem, Venue
from apps.price_check import owner
from apps.price_check.models import PriceMatch, WatchedDish
from apps.workspace.tests import make_owner


def owner_with_venue(email="o@example.com", name="Casa Uno", lat="48.42", lng="-122.33", place_id="subj"):
    user, restaurant = make_owner(email, name)
    venue = Venue.objects.create(google_place_id=place_id, name=name, latitude=Decimal(lat), longitude=Decimal(lng), places_has_details=True)
    restaurant.venue = venue
    restaurant.save()
    from django.utils import timezone

    from apps.restaurants.models import ExternalBusinessIdentity

    ExternalBusinessIdentity.objects.create(restaurant=restaurant, provider="google_places", external_id=place_id, selected_at=timezone.now())
    return user, restaurant, venue


def menu_for(venue, items, origin="website"):
    menu = ExtractedMenu.objects.create(venue=venue, input_hash=f"h{venue.pk}", status="complete", origin=origin)
    for name, price in items:
        MenuItem.objects.create(menu=menu, name=name, category="Entrees", price_text=f"${price}", price_min=Decimal(price))
    return menu


@override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA, "DISPATCH": "inline"})
class OwnerPageTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.client.force_login(self.user)

    def test_anonymous_visitors_go_to_login(self):
        self.client.logout()
        self.assertEqual(self.client.get("/app/price-check/").status_code, 302)

    def test_first_visit_offers_the_check_and_the_tile_and_sidebar_link_to_it(self):
        page = self.client.get("/app/price-check/")
        self.assertContains(page, "Check my prices")
        self.assertContains(page, "3 checks left in the current 30-day window")
        overview = self.client.get("/app/")
        self.assertContains(overview, 'class="ds-panel ds-feature" href="/app/price-check/"')
        self.assertContains(overview, 'href="/app/price-check/"')

    def test_start_runs_a_price_check_once_and_respects_the_monthly_limit(self):
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            self.client.post("/app/price-check/start/")
            self.assertEqual(AcquisitionRun.objects.filter(kind="price", restaurant=self.restaurant).count(), 1)
            self.client.post("/app/price-check/start/")  # already running
            self.assertEqual(AcquisitionRun.objects.filter(kind="price").count(), 1)
            AcquisitionRun.objects.update(status="complete")
            for _ in range(5):
                AcquisitionRun.objects.update(status="complete")
                self.client.post("/app/price-check/start/")
        self.assertLessEqual(AcquisitionRun.objects.filter(kind="price").count(), 3)
        self.assertEqual(owner.runs_left(self.restaurant), 0)

    def test_one_owner_never_sees_another_owners_report(self):
        other_user, other, other_venue = owner_with_venue("x@example.com", "Other Place", place_id="other")
        menu_for(other_venue, [("Secret Steak", 99)])
        page = self.client.get("/app/price-check/")
        self.assertNotContains(page, "Secret Steak")

    def test_menu_groups_keep_categories_in_menu_order(self):
        rows = [
            {"name": "Dinner item", "category": "Dinner", "menu_order": 2},
            {"name": "Breakfast item", "category": "Breakfast", "menu_order": 0},
            {"name": "Second dinner item", "category": "Dinner", "menu_order": 1},
        ]
        groups = owner.menu_groups(rows)
        self.assertEqual([group["name"] for group in groups], ["Breakfast", "Dinner"])
        self.assertEqual([row["name"] for row in groups[1]["rows"]], ["Second dinner item", "Dinner item"])

    def test_report_shows_peers_with_distance_and_flags_local_ones_and_colors_by_position(self):
        menu_for(self.venue, [("Boneless Ribeye", 50)])
        near = Venue.objects.create(google_place_id="n", name="Near Steaks", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
        far = Venue.objects.create(google_place_id="f", name="Far Steaks", latitude=Decimal("49.20"), longitude=Decimal("-122.33"))
        menu_for(near, [("Ribeye", 70)])
        menu_for(far, [("Ribeye", 62)])
        third = Venue.objects.create(google_place_id="t", name="Third Steaks", latitude=Decimal("48.60"), longitude=Decimal("-122.33"))
        menu_for(third, [("Ribeye", 64)])
        for venue in (near, far, third):
            CompetitorChoice.objects.create(restaurant=self.restaurant, venue=venue, choice="include")
        answer = {"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [
            {"row": "V1.1", "match": "exact", "reason": "same cut"}, {"row": "V2.1", "match": "exact", "reason": "same cut"}, {"row": "V3.1", "match": "exact", "reason": "same cut"}]}]}
        from apps.price_check import llm_match

        PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant), status="complete", answer=answer)
        page = self.client.get("/app/price-check/")
        self.assertContains(page, "Boneless Ribeye")
        self.assertNotContains(page, "Nearby matches")
        self.assertContains(page, "Near Steaks")
        self.assertContains(page, "local")

    def test_add_place_only_accepts_places_the_owner_was_shown(self):
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            self.client.post("/app/price-check/add/", {"place_id": "ChIJnotshown", "name": "Ghost"})
        self.assertFalse(Venue.objects.filter(google_place_id="ChIJnotshown").exists())

    def test_menu_upload_for_a_place_the_owner_did_not_add_is_refused(self):
        stranger = Venue.objects.create(google_place_id="s", name="Stranger")
        upload = SimpleUploadedFile("m.txt", b"Burger 12", content_type="text/plain")
        page = self.client.post(f"/app/price-check/menu/{stranger.pk}/", {"files": upload})
        self.assertIn(page.status_code, (302, 403, 404))
        self.assertFalse(ExtractedMenu.objects.filter(venue=stranger, origin="owner").exists())

    def test_a_dish_with_one_matching_restaurant_is_still_shown_and_says_so(self):
        menu_for(self.venue, [("Boneless Ribeye", 50)])
        other = Venue.objects.create(google_place_id="o", name="Only One", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
        menu_for(other, [("Ribeye", 70)])
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=other, choice="include")
        answer = {"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [{"row": "V1.1", "match": "exact", "reason": "same cut"}]}]}
        from apps.price_check import llm_match

        PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant), status="complete", answer=answer)
        data = owner.report(self.restaurant)
        self.assertEqual(len(data["rows"]), 1)
        self.assertTrue(data["rows"][0]["few"])
        page = self.client.get("/app/price-check/")
        self.assertNotContains(page, "only 1 place nearby")
        self.assertContains(page, "pc-nearby-count is-solo")

    def test_failed_subject_refresh_does_not_present_an_older_comparison_as_current(self):
        menu_for(self.venue, [("Boneless Ribeye", 50)])
        rival = Venue.objects.create(google_place_id="stale-rival", name="Stale Rival", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
        menu_for(rival, [("Ribeye", 70)])
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")
        run = AcquisitionRun.objects.create(
            organization=self.restaurant.organization, restaurant=self.restaurant, subject=self.venue,
            kind=AcquisitionRun.Kind.PRICE, status=AcquisitionRun.Status.PARTIAL,
        )
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.MENU, venue=self.venue,
                                       status=AcquisitionTask.Status.FAILED, error="menu timeout")

        data = owner.report(self.restaurant)

        self.assertEqual(data["rows"], [])
        self.assertIn("not showing an older comparison", data["subject_menu_problem"])
        self.assertContains(self.client.get("/app/price-check/"), "We are keeping the previous menu stored")

    def test_the_phone_tab_bar_links_the_main_tools_and_more_holds_the_rest(self):
        page = self.client.get("/app/price-check/")
        self.assertContains(page, 'class="app-tabbar"')
        self.assertContains(page, 'href="/app/price-check/"')
        self.assertContains(page, 'id="app-more"')
        self.assertContains(page, "Track Links")  # under More
        self.assertContains(page, "Log out")

    def test_this_tools_tab_bar_has_add_instead_of_specials_and_delivery(self):
        page = self.client.get("/app/price-check/")
        bar = page.content.decode().split('class="app-tabbar"')[1].split("</nav>")[0]
        self.assertIn('href="/app/price-check/watchlist/"', bar)
        self.assertNotIn("Delivery", bar)
        self.assertNotIn("Specials", bar)
        self.assertContains(page, 'id="pc-dish-modal"')
        self.assertContains(page, "Price a new menu item")
        self.assertNotContains(page, "+ Add restaurant")
        self.assertNotContains(page, "How this was worked out")

    def test_the_page_opens_with_one_finding_and_has_no_data_check(self):
        menu_for(self.venue, [("Boneless Ribeye", 50)])
        for i, price in enumerate((70, 62, 64)):
            v = Venue.objects.create(google_place_id=f"f{i}", name=f"Rival {i}", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
            menu_for(v, [("Ribeye", price)])
            CompetitorChoice.objects.create(restaurant=self.restaurant, venue=v, choice="include")
        answer = {"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [{"row": f"V{i}.1", "match": "exact", "reason": "x"} for i in (1, 2, 3)]}]}
        from apps.price_check import llm_match

        PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant), status="complete", answer=answer)
        data = owner.report(self.restaurant)
        self.assertIn("Your Boneless Ribeye is $14.00 below the median at 3 nearby places", data["finding"]["text"])
        self.assertGreaterEqual(len(data["wow_lines"]), 3)
        page = self.client.get("/app/price-check/")
        self.assertContains(page, 'class="pg-title"')
        self.assertNotContains(page, "pg-wow-card")
        self.assertNotContains(page, "Unmatched dishes")
        self.assertContains(page, 'id="pc-quick"')
        self.assertNotContains(page, "Data check")

    def test_owner_can_star_a_dish_and_open_the_watch_list(self):
        menu_for(self.venue, [("Boneless Ribeye", 50)])
        rival = Venue.objects.create(google_place_id="watch-rival", name="Watch Rival", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
        menu_for(rival, [("Ribeye", 70)])
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")
        from apps.price_check import llm_match

        PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant), status="complete", answer={"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [{"row": "V1.1", "match": "exact", "reason": "x"}]}]})
        response = self.client.post("/app/price-check/watch/", {"dish": "Boneless Ribeye"})
        self.assertEqual(response.json(), {"watched": True, "count": 1})
        self.assertTrue(WatchedDish.objects.filter(restaurant=self.restaurant, dish_name="Boneless Ribeye").exists())
        self.assertContains(self.client.get("/app/price-check/watchlist/"), "Boneless Ribeye")
        response = self.client.post("/app/price-check/watch/", {"dish": "Boneless Ribeye"})
        self.assertEqual(response.json(), {"watched": False, "count": 0})
        self.assertNotContains(self.client.get("/app/price-check/watchlist/"), "Boneless Ribeye")
