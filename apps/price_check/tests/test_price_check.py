from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Organization
from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorEntry, CompetitorSet, Venue
from apps.market_data.services import runner
from apps.menu_analysis.tests.test_dish_compare import venue_with_menu
from apps.menu_analysis.models import Ingredient
from apps.price_check import services
from django.utils import timezone

from apps.restaurants.models import ExternalBusinessIdentity, Restaurant

DISPATCH = override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA, "DISPATCH": "inline_test_off"})


def make_restaurant(venue):
    org = Organization.objects.create(name="Org", slug=f"org-{venue.pk}")
    restaurant = Restaurant.objects.create(organization=org, name=venue.name, venue=venue, website=venue.website)
    ExternalBusinessIdentity.objects.create(restaurant=restaurant, provider="google_places", external_id=venue.google_place_id, selected_at=timezone.now())
    return restaurant


class StartTests(TestCase):
    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="subj", name="Subject", website="https://s.example", places_has_details=True)
        self.restaurant = make_restaurant(self.venue)

    def test_start_queues_only_search_and_the_subjects_menu(self):
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            run = runner.start_price_check(self.restaurant)
        self.assertEqual(run.kind, AcquisitionRun.Kind.PRICE)
        kinds = set(run.tasks.values_list("kind", flat=True))
        self.assertLessEqual(kinds, {"discover", "crawl", "details"})
        self.assertTrue({"discover", "crawl"} <= kinds)

    def test_second_start_returns_the_running_check(self):
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            first = runner.start_price_check(self.restaurant)
            again = runner.start_price_check(self.restaurant)
        self.assertEqual(first.pk, again.pk)

    def test_linked_venue_restores_a_missing_google_identity(self):
        from apps.market_data.services.venues import ensure_subject_venue

        ExternalBusinessIdentity.objects.filter(restaurant=self.restaurant).delete()
        ensure_subject_venue(self.restaurant)
        identity = ExternalBusinessIdentity.objects.get(restaurant=self.restaurant, provider="google_places")
        self.assertEqual(identity.external_id, self.venue.google_place_id)

    def test_competitor_lanes_are_menus_only_for_a_price_check(self):
        from apps.market_data.services.competitors import _queue_competitor_lanes

        rival = Venue.objects.create(google_place_id="rival", name="Rival", places_has_details=True)
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            run = runner.start_price_check(self.restaurant)
            _queue_competitor_lanes(run, rival, 1)
        self.assertEqual(set(run.tasks.filter(venue=rival).values_list("kind", flat=True)), {"crawl"})

    def test_plan_makes_no_call_and_states_the_limits(self):
        info = services.plan(self.restaurant)
        self.assertEqual(info["discovery_calls"], 0)  # Google finds the rivals; no AI search by default
        self.assertEqual(info["google_sweep"]["tiles"], 0 if self.restaurant.venue.latitude is None else 9)
        self.assertEqual(info["competitor_limit"], 40)
        self.assertEqual(AcquisitionRun.objects.count(), 0)


class ComparisonTests(TestCase):
    def setUp(self):
        for name, category in (("beef", "protein"), ("salmon", "seafood"), ("chicken", "protein")):
            Ingredient.objects.create(name=name, category=category)
        self.subject = venue_with_menu("subj", [("Entrees", "Ribeye", ["beef"], Decimal("48"))])
        self.subject.places_has_details = True
        self.subject.save()
        self.restaurant = make_restaurant(self.subject)
        competitor_set = CompetitorSet.objects.create(subject=self.subject, status="resolved")
        self.peers = [venue_with_menu(f"p{i}", [("Entrees", f"Steak {i}", ["beef"], Decimal(38 + i))]) for i in range(3)]
        self.casual = venue_with_menu("casual", [("Entrees", "Chicken plate", ["chicken"], Decimal("15"))])
        for rank, (v, occasion) in enumerate([(p, "direct") for p in self.peers] + [(self.casual, "family_casual")], 1):
            CompetitorEntry.objects.create(competitor_set=competitor_set, rank=rank, ai_name=v.name, occasion=occasion, match_status="matched", venue=v)

    def test_comparison_uses_peers_only(self):
        data = services.comparison(self.restaurant)
        self.assertEqual(len(data["peers"]), 3)
        ribeye = data["result"]["dishes"][0]
        self.assertEqual((ribeye["status"], ribeye["median"], ribeye["position"]), ("compared", Decimal("39"), "above"))
        self.assertEqual([r["tier"] for r in data["roster"]], ["peer", "peer", "peer", "adjacent"])


class StaffPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.staff = User.objects.create_user(username="staff", email="staff@example.com", password="pw", is_staff=True)
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw")
        self.venue = Venue.objects.create(google_place_id="subj", name="Subject", places_has_details=True)
        self.restaurant = make_restaurant(self.venue)

    def test_owners_get_a_404_and_staff_see_the_pages(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("price-check-home")).status_code, 404)
        self.assertEqual(self.client.get(reverse("price-check-detail", args=[self.restaurant.pk])).status_code, 404)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("price-check-home")), "Menu price check")
        self.assertEqual(self.client.get(reverse("price-check-detail", args=[self.restaurant.pk])).status_code, 200)

    def test_preview_spends_nothing_and_start_queues_one_run(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("price-check-home"), {"restaurant": self.restaurant.pk}), "nothing has been spent yet")
        self.assertEqual(AcquisitionRun.objects.count(), 0)
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            response = self.client.post(reverse("price-check-start"), {"restaurant": self.restaurant.pk})
        self.assertRedirects(response, reverse("price-check-detail", args=[self.restaurant.pk]))
        self.assertEqual(AcquisitionRun.objects.filter(kind="price").count(), 1)

    def test_command_defaults_to_a_dry_run(self):
        import io

        out = io.StringIO()
        call_command("price_check", "--restaurant", str(self.restaurant.pk), stdout=out)
        self.assertIn("Dry run only", out.getvalue())
        self.assertEqual(AcquisitionRun.objects.count(), 0)


class DetailRenderTests(ComparisonTests):
    def test_detail_page_shows_dishes_and_roles(self):
        user = get_user_model().objects.create_user(username="s2", password="pw", is_staff=True)
        self.client.force_login(user)
        page = self.client.get(reverse("price-check-detail", args=[self.restaurant.pk]))
        self.assertContains(page, "Ribeye")
        self.assertContains(page, "above the median")
        self.assertContains(page, "adjacent")


class MatchingTests(TestCase):
    def test_comparison_matches_menus_that_were_only_collected(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.menu_analysis.models import DishIngredient

        Ingredient.objects.create(name="beef", category="protein")
        subject = Venue.objects.create(google_place_id="subj", name="Subject", places_has_details=True)
        menu = ExtractedMenu.objects.create(venue=subject, input_hash="s", status="complete")
        MenuItem.objects.create(menu=menu, name="Ribeye", category="Entrees", description="beef", price_min=Decimal("40"))
        restaurant = make_restaurant(subject)
        self.assertFalse(DishIngredient.objects.exists())
        services.comparison(restaurant)
        self.assertTrue(DishIngredient.objects.filter(venue=subject).exists())


class ChainTests(TestCase):
    def test_a_chain_counts_once_even_on_different_websites(self):
        names = ["Anthony\u2019s at Cap Sante Marina", "Anthony's Hearthfire Grill, Bellingham", "The Oyster Bar", "Cask & Cleaver Steakhouse", "13moons Restaurant", "The Steak House"]
        venues = [Venue.objects.create(google_place_id=f"c{i}", name=n) for i, n in enumerate(names)]
        kept = [v.name for v in services._one_per_chain(venues)]
        self.assertEqual(kept, [names[0], "The Oyster Bar", "Cask & Cleaver Steakhouse", "13moons Restaurant", "The Steak House"])


class SweepTests(TestCase):
    def place(self, place_id, name, **extra):
        base = {"id": place_id, "displayName": {"text": name}, "formattedAddress": "1 Main", "businessStatus": "OPERATIONAL", "primaryType": "steak_house",
                "location": {"latitude": 48.42, "longitude": -122.33}}
        return {**base, **extra}

    def test_google_sweep_runs_first_queues_menu_reads_once_and_skips_closed_and_far_places(self):
        from apps.market_data.models import AcquisitionTask
        from apps.market_data.services import competitors

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind="discover")
        found = [self.place("a", "Prime House"), self.place("b", "Burger Barn", primaryType="fast_food_restaurant"), self.place("c", "Old Grill", businessStatus="CLOSED_PERMANENTLY"),
                 self.place("d", "Far Steaks", location={"latitude": 49.5, "longitude": -122.33}), self.place("subj", "Subject")]
        with override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA, "PRICE_CHECK_SEARCHES": ["steakhouse"], "PRICE_CHECK_TILES": 1}), \
                mock.patch.object(competitors, "search_text_page", return_value=(found, "", mock.Mock(estimated_cost_usd=None))) as search:
            first = competitors._sweep_first(run, subject, task)
            again = competitors._sweep_first(run, subject, task)  # a retry reuses the saved sweep and queues nothing twice
        self.assertEqual((first, again), (2, 2))
        self.assertEqual(search.call_count, 1)
        self.assertEqual(run.tasks.filter(kind="crawl").count(), 2)
        entry = CompetitorSet.objects.get(prompt_version=competitors.SWEEP_VERSION).entries.get(ai_name="Prime House")
        self.assertEqual((entry.ai_name, entry.match_status), ("Prime House", "matched"))
        self.assertTrue(entry.reason.startswith("Google search:"))

    def test_adaptive_sweep_stops_at_target_and_uses_the_lean_discovery_mask(self):
        from apps.market_data.services import competitors
        from django.conf import settings

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind="discover")
        found = [self.place("a", "Prime House"), self.place("b", "Burger Barn")]
        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA
        with override_settings(MARKET_DATA={**settings_now, "PRICE_CHECK_DISCOVERY_STRATEGY": "adaptive", "PRICE_CHECK_DISCOVERY_MAX_QUERIES": 2,
                                             "PRICE_CHECK_DISCOVERY_TARGET": 2, "PRICE_CHECK_DISCOVERY_FALLBACK_MIN": 1,
                                             "PRICE_CHECK_TILES": 3, "PRICE_CHECK_SWEEP_MAX": 2}), \
                mock.patch.object(competitors, "search_text_page", return_value=(found, "next", mock.Mock(estimated_cost_usd=None))) as search:
            competitors._sweep_first(run, subject, task)
        self.assertEqual(search.call_count, 1)
        self.assertEqual(search.call_args.kwargs["field_mask"], settings.PLACES_TEXT_SEARCH_DISCOVERY_FIELDS)
        self.assertEqual(CompetitorSet.objects.get(prompt_version=competitors.ADAPTIVE_SWEEP_VERSION).entries.count(), 2)
        self.assertIn("Discovery adaptive: 1 requests", AcquisitionTask.objects.get(pk=task.pk).detail)

    def test_staged_sweep_stops_in_the_five_mile_band_when_the_local_target_is_met(self):
        from apps.market_data.services import competitors

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind="discover")
        found = [self.place("a", "Prime House"), self.place("b", "Burger Barn")]
        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA
        with override_settings(MARKET_DATA={**settings_now, "PRICE_CHECK_DISCOVERY_STRATEGY": "staged", "PRICE_CHECK_DISCOVERY_RADII_MILES": (5, 10, 20),
                                             "PRICE_CHECK_DISCOVERY_LOCAL_TARGET": 2, "PRICE_CHECK_DISCOVERY_TARGET": 5,
                                             "PRICE_CHECK_DISCOVERY_MAX_QUERIES": 1, "PRICE_CHECK_SEARCHES": ["steakhouse"],
                                             "PRICE_CHECK_SWEEP_REQUESTS": 10}), \
                mock.patch.object(competitors, "search_text_page", return_value=(found, "", mock.Mock(estimated_cost_usd=None))) as search:
            competitors._sweep_first(run, subject, task)
        self.assertEqual(search.call_count, 1)
        self.assertEqual(CompetitorSet.objects.get(prompt_version=competitors.SWEEP_VERSION).entries.count(), 2)
        self.assertIn("staged across 5,10,20 mi", AcquisitionTask.objects.get(pk=task.pk).detail)

    def test_sparse_adaptive_sweep_falls_back_to_legacy_fields(self):
        from apps.market_data.services import competitors
        from django.conf import settings

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind="discover")
        place = self.place("a", "Prime House")
        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA

        def fake_search(query, **kwargs):
            return [place], "", mock.Mock(estimated_cost_usd=None)

        with override_settings(MARKET_DATA={**settings_now, "PRICE_CHECK_DISCOVERY_STRATEGY": "adaptive", "PRICE_CHECK_DISCOVERY_MAX_QUERIES": 1,
                                             "PRICE_CHECK_DISCOVERY_TARGET": 3, "PRICE_CHECK_DISCOVERY_FALLBACK_MIN": 2,
                                             "PRICE_CHECK_TILES": 1, "PRICE_CHECK_SEARCHES": ["steakhouse"], "PRICE_CHECK_SWEEP_PAGES": 1,
                                             "PRICE_CHECK_SWEEP_MAX": 1}), \
                mock.patch.object(competitors, "search_text_page", side_effect=fake_search) as search:
            competitors._sweep_first(run, subject, task)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(search.call_args_list[0].kwargs["field_mask"], settings.PLACES_TEXT_SEARCH_DISCOVERY_FIELDS)
        self.assertEqual(search.call_args_list[1].kwargs["field_mask"], settings.PLACES_TEXT_SEARCH_FIELDS)
        self.assertIn("legacy_fallback", AcquisitionTask.objects.get(pk=task.pk).detail)


class TileSweepTests(TestCase):
    def test_tiles_cover_the_area_and_the_middle_one_is_first(self):
        from apps.market_data.services import competitors

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        tiles = competitors.sweep_tiles(subject)
        self.assertEqual(len(tiles), 9)
        south, west, north, east = tiles[0]
        self.assertTrue(south < 48.42 < north and west < -122.33 < east)
        self.assertLess(min(t[0] for t in tiles), 48.42 - 0.4)

    def test_sweep_pages_while_new_places_arrive_ranks_by_how_many_queries_found_them_and_stays_in_the_cap(self):
        from apps.market_data.models import AcquisitionTask
        from apps.market_data.services import competitors

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind="discover")

        def place(i):
            return {"id": f"p{i}", "displayName": {"text": f"Place {i}"}, "businessStatus": "OPERATIONAL", "primaryType": "restaurant", "location": {"latitude": 48.43, "longitude": -122.33}}

        def fake(query, **kwargs):
            if kwargs.get("page_token") == "next":
                return [place(i) for i in range(20, 30)], "", mock.Mock(estimated_cost_usd=None)
            ids = range(10) if query == "steakhouse" else range(5, 12)
            return [place(i) for i in ids], "next", mock.Mock(estimated_cost_usd=None)
        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA
        with override_settings(MARKET_DATA={**settings_now, "PRICE_CHECK_SEARCHES": ["steakhouse", "pub burgers"], "PRICE_CHECK_TILES": 1, "PRICE_CHECK_SWEEP_REQUESTS": 3}), \
                mock.patch.object(competitors, "search_text_page", side_effect=fake) as search:
            competitors._sweep_first(run, subject, task)
        self.assertEqual(search.call_count, 3)  # the request cap stops it
        entries = list(CompetitorSet.objects.get(prompt_version=competitors.SWEEP_VERSION).entries.order_by("rank"))
        self.assertIn(entries[0].ai_name, {"Place 5", "Place 6", "Place 7", "Place 8", "Place 9"})  # found by both queries
        self.assertIn("steakhouse", entries[0].reason)


class SharedCellCacheTests(TestCase):
    def test_a_neighbour_reuses_the_cached_cell_search_and_pays_for_no_google_request(self):
        from apps.market_data.models import AcquisitionTask, SearchCell
        from apps.market_data.services import competitors

        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA
        one = Venue.objects.create(google_place_id="one", name="One", latitude=Decimal("48.4200"), longitude=Decimal("-122.3300"))
        two = Venue.objects.create(google_place_id="two", name="Two", latitude=Decimal("48.4300"), longitude=Decimal("-122.3200"))
        self.assertEqual(competitors.sweep_tiles(one)[0], competitors.sweep_tiles(two)[0])  # same world-grid cell
        place = {"id": "p1", "displayName": {"text": "Place"}, "businessStatus": "OPERATIONAL", "primaryType": "restaurant", "location": {"latitude": 48.43, "longitude": -122.33}}
        runs = []
        for venue in (one, two):
            restaurant = make_restaurant(venue)
            run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=venue, kind=AcquisitionRun.Kind.PRICE)
            runs.append((run, venue, AcquisitionTask.objects.create(run=run, kind="discover")))
        with override_settings(MARKET_DATA={**settings_now, "PRICE_CHECK_SEARCHES": ["steakhouse"], "PRICE_CHECK_TILES": 1}), \
                mock.patch.object(competitors, "search_text_page", return_value=([place], "", mock.Mock(estimated_cost_usd=None))) as search:
            for run, venue, task in runs:
                competitors._sweep_first(run, venue, task)
        self.assertEqual(search.call_count, 1)  # the second restaurant read the saved cell
        self.assertEqual(SearchCell.objects.count(), 1)
        self.assertEqual(CompetitorSet.objects.filter(prompt_version=competitors.SWEEP_VERSION).count(), 2)


class StaleMatchTests(TestCase):
    def test_a_matching_pass_stuck_for_half_an_hour_is_closed_so_the_page_stops_waiting(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.price_check import llm_match
        from apps.price_check.models import PriceMatch

        restaurant = make_restaurant(Venue.objects.create(google_place_id="s", name="S", latitude=Decimal("48.4"), longitude=Decimal("-122.3")))
        match = PriceMatch.objects.create(restaurant=restaurant, input_hash="x", approx_input_tokens=1)
        PriceMatch.objects.filter(pk=match.pk).update(created_at=timezone.now() - timedelta(minutes=45))
        self.assertEqual(llm_match.expire_stale(restaurant), 1)
        match.refresh_from_db()
        self.assertEqual(match.status, PriceMatch.Status.FAILED)


class LaneTests(TestCase):
    def test_lanes_come_from_the_subjects_own_menu(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.market_data.services.competitors import discovery_prompt, menu_lanes

        subject = Venue.objects.create(google_place_id="subj", name="Subject")
        menu = ExtractedMenu.objects.create(venue=subject, input_hash="s", status="complete")
        for name in ("Prime Rib", "Prime Burger", "Steak Bite Pasta", "Sockeye Salmon"):
            MenuItem.objects.create(menu=menu, name=name, category="Entrees")
        labels = [label for label, _ in menu_lanes(subject)]
        self.assertTrue({"prime rib", "steaks", "burgers", "pasta and Italian entrees", "seafood"}.issubset(labels))
        prompt = discovery_prompt(subject, 45, by_menu=True)
        self.assertIn("burgers", prompt)
        self.assertIn("ANY type", prompt)


class ShortNameTests(TestCase):
    def test_a_short_name_matches_the_longer_official_name(self):
        subject = Venue.objects.create(google_place_id="subj", name="Subject", city="Mount Vernon")
        restaurant = make_restaurant(subject)
        place = {"id": "g1", "displayName": {"text": "Il Granaio Authentic Italian Restaurant"}, "businessStatus": "OPERATIONAL"}
        with mock.patch("apps.integrations.services.places.search_text_near", return_value=([place], mock.Mock())):
            self.assertEqual(services.add_competitor(restaurant, "Il Granaio").google_place_id, "g1")


class AdaptiveDiscoveryTests(TestCase):
    def test_menu_first_and_profile_cache(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.market_data.services import competitors
        from apps.market_data.services.outcomes import Wait

        subject = Venue.objects.create(google_place_id="b", name="Bistro", primary_type="family_restaurant")
        run = services.start(make_restaurant(subject))
        task = run.tasks.get(kind="discover")
        self.assertIsInstance(competitors.run_discover(task), Wait)
        self.assertEqual(competitors.sweep_plan(subject)[0], ["family restaurant"])
        menu = ExtractedMenu.objects.create(venue=subject, input_hash="b", status="partial")
        MenuItem.objects.create(menu=menu, name="Eggs Benedict", category="Breakfast")
        queries, _ = competitors.sweep_plan(subject)
        self.assertEqual(queries[0], "breakfast and brunch")
        self.assertNotIn("steakhouse", queries)
        run.tasks.exclude(pk=task.pk).update(status="succeeded")
        places = [dict(id=t, businessStatus="OPERATIONAL", primaryType=t, displayName={"text": t})
                  for t in ("brunch_restaurant", "breakfast_restaurant", "cafe", "mexican_restaurant")]
        with mock.patch.object(competitors, "_search_cell", return_value=(places, 1)):
            competitors.run_discover(task)
        self.assertEqual(run.competitor_set.entries.count(), 4)
        MenuItem.objects.create(menu=menu, name="Miso Ramen")
        self.assertIsNone(competitors._cached_set(subject, competitors.SWEEP_VERSION))

    def test_varied_menus(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.market_data.services.competitors import sweep_plan

        for dish, expected in [("Unagi sushi", "sushi"), ("Pork Tacos", "taqueria"),
                               ("Sour Cherry Khachapuri", "restaurants serving Sour Cherry Khachapuri"),
                               ("Masala dosa", "Indian restaurant"), ("Margherita Pizza", "pizza"),
                               ("Prime Rib", "prime rib restaurant"), ("Café Latte", "coffee shop")]:
            venue = Venue.objects.create(name=dish, google_place_id=dish)
            menu = ExtractedMenu.objects.create(venue=venue, input_hash="x", status="complete")
            MenuItem.objects.create(menu=menu, name=dish)
            self.assertIn(expected, sweep_plan(venue)[0])

    def test_large_breakfast_menu_is_not_a_steakhouse(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.market_data.services.competitors import sweep_plan

        venue = Venue.objects.create(name="Bistro", google_place_id="c", primary_type="family_restaurant")
        menu = ExtractedMenu.objects.create(venue=venue, input_hash="x", status="partial")
        MenuItem.objects.bulk_create([MenuItem(menu=menu, category="Breakfast", name=f"Scramble {i}") for i in range(20)])
        MenuItem.objects.create(menu=menu, name="Country Ham Steak", category="Breakfast side")
        MenuItem.objects.create(menu=menu, name="Steak Frites", category="Dinner")
        queries, _ = sweep_plan(venue)
        self.assertEqual(queries[0], "breakfast and brunch")
        self.assertNotIn("steakhouse", queries)

    def test_different_restaurants_sharing_a_first_word(self):
        self.assertNotEqual(services.chain_key(Venue(name="Portland Bakery")), services.chain_key(Venue(name="Portland Bistro")))
        self.assertNotEqual(services.chain_key(Venue(name="寿司")), services.chain_key(Venue(name="拉麺")))

    def test_local_before_popular(self):
        from apps.market_data.services.price_discovery import rank
        self.assertLess(rank({"distance": 1200, "queries": ["a"]}, 5),
                        rank({"distance": 50000, "queries": ["a", "b", "c"]}, 5))

    def test_price_evidence(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.market_data.services.published_prices import recover

        venue = Venue.objects.create(google_place_id="x", name="X")
        menu = ExtractedMenu.objects.create(venue=venue, input_hash="x", status="partial")
        for name in ("Fried Zucchini", "Toast", "Pie", "Fruit", "Soup"):
            MenuItem.objects.create(menu=menu, name=name, source_url="lunch", price_text="MP" if name == "Soup" else "")
        page = "-\n\nFried Zucchini\n\n15.00\nToast\n$3\nToast\n$4\nPie\n$5\n$8\nSoup\n$10"
        recover(menu, [{"url": "lunch", "markdown": page}, {"url": "other", "markdown": "Fruit\n$6"}])
        self.assertEqual(list(menu.items.exclude(price_min=None).values_list("name", "price_min")), [("Fried Zucchini", 15)])


class DishSearchTests(TestCase):
    def _subject(self):
        from apps.market_data.models import ExtractedMenu, MenuItem

        subject = Venue.objects.create(google_place_id="subj", name="Subject")
        menu = ExtractedMenu.objects.create(venue=subject, input_hash="s", status="complete")
        for name in ("Prime Rib", "Boneless Ribeye", "Prime Burger", "Steak Bite Pasta"):
            MenuItem.objects.create(menu=menu, name=name, category="Entrees")
        return subject

    def test_groups_name_the_real_dishes_and_the_prompt_asks_for_the_dish(self):
        from apps.market_data.services import dish_search

        subject = self._subject()
        groups = dict(dish_search.dish_groups(subject))
        self.assertEqual(groups["steaks"], ["Boneless Ribeye", "Steak Bite Pasta"])
        self.assertEqual(groups["burgers"], ["Prime Burger"])
        prompt = dish_search.dish_prompt(subject, "burgers", ["Prime Burger"], 12)
        self.assertIn("Prime Burger", prompt)
        self.assertIn("Pubs, taverns", prompt)

    def test_merge_keeps_a_place_named_by_two_lanes_once(self):
        from apps.market_data.services import dish_search

        a = {"candidates": [{"name": "Corner Pub", "reason": "burgers"}, {"name": "Il Granaio", "reason": "pasta"}]}
        b = {"candidates": [{"name": "The Corner Pub", "reason": "x"}, {"name": "Corner Pub!", "reason": "y"}]}
        merged = dish_search.merge([a, b])
        self.assertEqual([c["name"] for c in merged["candidates"]], ["Corner Pub", "Il Granaio", "The Corner Pub"])

    def test_dish_search_plan_lists_one_call_per_lane_when_switched_on(self):
        subject = self._subject()
        restaurant = make_restaurant(subject)
        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA
        with override_settings(MARKET_DATA={**settings_now, "PRICE_CHECK_DISH_SEARCH": True}):
            plan = runner.price_check_plan(restaurant)
        self.assertGreaterEqual(plan["discovery_calls"], 3)
        self.assertEqual(runner.price_check_plan(restaurant)["discovery_calls"], 0)


class StopTests(TestCase):
    def test_stop_closes_a_stuck_run_so_a_new_one_can_start(self):
        subject = Venue.objects.create(google_place_id="subj", name="Subject")
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind="discover", status="running")
        from apps.ops_console.views import price_check

        self.assertEqual(price_check({"restaurant_id": restaurant.pk, "stop": True})["stopped"], run.pk)
        run.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual((run.status, task.status), ("failed", "failed"))
        self.assertIsNone(runner.active_price_run(restaurant))

    def test_extract_recovery_queues_without_running_provider_in_http_request(self):
        subject = Venue.objects.create(google_place_id="subj-recovery", name="Subject")
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        task = AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.MENU, venue=subject, status=AcquisitionTask.Status.FAILED)
        from apps.ops_console.views import price_check

        with mock.patch("apps.market_data.services.dispatch.enqueue") as enqueue, mock.patch("apps.market_data.services.runner.execute_task") as execute:
            result = price_check({"restaurant_id": restaurant.pk, "extract_now": task.pk})
        task.refresh_from_db()
        self.assertTrue(result["queued"])
        self.assertEqual(task.status, AcquisitionTask.Status.QUEUED)
        execute.assert_not_called()
        enqueue.assert_called_once_with(task, 0)


class MenusTextTests(TestCase):
    def test_text_has_row_ids_skips_drinks_and_unpriced_rival_rows(self):
        from apps.market_data.models import ExtractedMenu, MenuItem

        subject = Venue.objects.create(google_place_id="subj", name="Subject", city="Mount Vernon")
        restaurant = make_restaurant(subject)
        own = ExtractedMenu.objects.create(venue=subject, input_hash="s", status="complete")
        MenuItem.objects.create(menu=own, name="Prime Rib", category="Entrees", price_text="$43")
        rival = Venue.objects.create(google_place_id="r", name="Rival", city="Bow")
        menu = ExtractedMenu.objects.create(venue=rival, input_hash="r", status="complete")
        MenuItem.objects.create(menu=menu, name="Ribeye", category="Steaks", price_text="$50", description="12 oz")
        MenuItem.objects.create(menu=menu, name="House Wine", category="Wine", price_text="$9")
        MenuItem.objects.create(menu=menu, name="Soup", category="Starters")
        from apps.market_data.models import CompetitorChoice

        CompetitorChoice.objects.create(restaurant=restaurant, venue=rival, choice="include")
        text = services.menus_text(restaurant)
        self.assertIn("S.1 | Entrees | Prime Rib | $43", text)
        self.assertIn("V1.", text)
        self.assertIn("Ribeye | $50 | 12 oz", text)
        self.assertNotIn("House Wine", text)
        self.assertNotIn("Soup", text)


class LlmMatchTests(TestCase):
    def test_code_reads_the_prices_drops_bad_rows_and_downgrades_a_false_exact(self):
        from apps.market_data.models import CompetitorChoice, ExtractedMenu, MenuItem
        from apps.price_check import llm_match

        subject = Venue.objects.create(google_place_id="subj", name="Subject", city="Mount Vernon")
        restaurant = make_restaurant(subject)
        own = ExtractedMenu.objects.create(venue=subject, input_hash="s", status="complete")
        MenuItem.objects.create(menu=own, name="Boneless Ribeye", category="Steaks", price_min=Decimal("50"), price_text="$50", description="14 oz")
        for place, items in (("a", [("Ribeye", "$55", "14 oz"), ("Ribeye", "$12", "")]), ("b", [("Bone-in Ribeye", "$69", "20 oz")]), ("c", [("NY Strip", "$45", "12 oz")])):
            rival = Venue.objects.create(google_place_id=place, name=f"Rival {place}", city="Bow")
            menu = ExtractedMenu.objects.create(venue=rival, input_hash=place, status="complete")
            for name, price, description in items:
                MenuItem.objects.create(menu=menu, name=name, category="Steaks", price_text=price, price_min=Decimal(price.strip("$")), description=description)
            CompetitorChoice.objects.create(restaurant=restaurant, venue=rival, choice="include")
        answer = {"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [
            {"row": "V1.1", "match": "exact", "reason": "same"}, {"row": "V1.2", "match": "exact", "reason": "priced $12"},
            {"row": "V2.1", "match": "exact", "reason": "bone-in"}, {"row": "V3.1", "match": "similar", "reason": "strip"}, {"row": "V9.9", "match": "exact", "reason": "made up"}]}]}
        result = llm_match.compare(restaurant, answer)
        row = result["dishes"][0]
        self.assertEqual((row["peers"], row["low"], row["high"]), (3, Decimal("45.00"), Decimal("69.00")))
        self.assertEqual(row["median"], Decimal("55.00"))
        kinds = {m["venue"]: m["match"] for m in row["matches"]}
        self.assertEqual(kinds["Rival a"], "exact")
        self.assertEqual(kinds["Rival b"], "similar")  # 20 oz is not 14 oz
        self.assertEqual({reason for _, reason in result["dropped"]}, {"price $12.00 is a different class from $50.00", "row not found"})


class ModelMatchingTests(TestCase):
    def setUp(self):
        from apps.market_data.models import CompetitorChoice, ExtractedMenu, MenuItem

        for name, category in (("beef", "protein"),):
            Ingredient.objects.create(name=name, category=category)
        self.subject = Venue.objects.create(google_place_id="subj", name="Subject", city="Mount Vernon")
        self.restaurant = make_restaurant(self.subject)
        own = ExtractedMenu.objects.create(venue=self.subject, input_hash="s", status="complete")
        MenuItem.objects.create(menu=own, name="Boneless Ribeye", category="Steaks", price_min=Decimal("50"), price_text="$50", description="14 oz")
        rival = Venue.objects.create(google_place_id="a", name="Rival A", city="Bow")
        menu = ExtractedMenu.objects.create(venue=rival, input_hash="a", status="complete")
        MenuItem.objects.create(menu=menu, name="Ribeye", category="Steaks", price_min=Decimal("60"), price_text="$60", description="14 oz")
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")
        self.answer = {"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [{"row": "V1.1", "match": "exact", "reason": "same cut"}]}]}

    def gateway(self):
        gateway = mock.Mock()
        gateway.generate.return_value = {"structured_output": self.answer, "request_id": "r1", "estimated_cost_usd": "0.008"}
        return gateway

    def test_two_calls_are_saved_and_the_comparison_uses_them(self):
        from apps.price_check import llm_match
        from apps.price_check.models import PriceMatch

        match = PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant))
        gateway = self.gateway()
        llm_match.execute(match.pk, gateway=gateway)
        self.assertEqual(gateway.generate.call_count, 2)
        self.assertEqual(PriceMatch.objects.get().status, "complete")
        self.assertIsNotNone(PriceMatch.objects.get().second_answer)
        data = services.comparison(self.restaurant)
        self.assertEqual(data["matching"]["method"], "model")
        row = data["result"]["dishes"][0]
        self.assertEqual((row["status"], row["basis"], row["median"], row["position"]), ("compared", "exact", Decimal("60"), "below"))

    def test_only_matches_both_passes_chose_are_kept_and_exact_needs_both(self):
        from apps.price_check import llm_match
        from apps.price_check.models import PriceMatch

        def dish(*matches):
            return {"dishes": [{"owner_row": "S.1", "owner_dish": "X", "note": "", "matches": [{"row": r, "match": k, "reason": ""} for r, k in matches]}]}

        match = PriceMatch(answer=dish(("V1.1", "exact"), ("V2.1", "exact"), ("V3.1", "similar")), second_answer=dish(("V1.1", "similar"), ("V3.1", "similar"), ("V4.1", "exact")))
        kept = {m["row"]: m["match"] for m in llm_match.agreed(match)["dishes"][0]["matches"]}
        self.assertEqual(kept, {"V1.1": "similar", "V3.1": "similar"})  # V2 and V4 only one pass chose; V1 exact only once
        self.assertEqual(llm_match.agreed(PriceMatch(answer=dish(("V1.1", "exact"))))["dishes"][0]["matches"][0]["match"], "exact")  # no second pass: as is

    def test_identical_menus_reuse_the_saved_answer_and_changed_menus_do_not(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.price_check import llm_match
        from apps.price_check.models import PriceMatch

        PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant), status="complete", answer=self.answer)
        record, reason = llm_match.start(self.restaurant)
        self.assertEqual((record.status, PriceMatch.objects.count()), ("complete", 1))
        MenuItem.objects.create(menu=ExtractedMenu.objects.get(venue=self.subject), name="Prime Rib", category="Steaks", price_min=Decimal("43"))
        self.assertIsNone(llm_match.latest_complete(self.restaurant))
        self.assertEqual(services.comparison(self.restaurant)["matching"]["method"], "code")

    def test_start_refuses_without_rival_menus_and_over_the_token_limit(self):
        from apps.price_check import llm_match

        with override_settings(PRICE_CHECK_MATCH={"MAX_INPUT_TOKENS": 10, "DISPATCH": "queue"}):
            record, reason = llm_match.start(self.restaurant)
        self.assertIsNone(record)
        self.assertIn("limit", reason)


class CacheFailureTests(TestCase):
    def test_a_broken_cache_never_takes_the_page_down(self):
        from apps.price_check import owner

        with mock.patch("django.core.cache.cache.get", side_effect=RuntimeError("no table")), mock.patch("django.core.cache.cache.set", side_effect=RuntimeError("no table")):
            self.assertIsNone(owner._cache_get("k"))
            owner._cache_set("k", 1, 5)  # does not raise


class RunJustEndedTests(TestCase):
    def test_right_after_a_run_ends_the_page_says_matching_not_couldnt_match(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.price_check import owner

        subject = Venue.objects.create(google_place_id="s9", name="S9", latitude=Decimal("48.4"), longitude=Decimal("-122.3"))
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE, status=AcquisitionRun.Status.PARTIAL, finished_at=timezone.now())
        self.assertTrue(owner._light(restaurant)["waiting_on_model"])
        AcquisitionRun.objects.filter(pk=run.pk).update(finished_at=timezone.now() - timedelta(minutes=10))
        self.assertFalse(owner._light(restaurant)["waiting_on_model"])
