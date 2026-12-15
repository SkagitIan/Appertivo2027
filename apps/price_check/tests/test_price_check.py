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

    def test_competitor_lanes_are_menus_only_for_a_price_check(self):
        from apps.market_data.services.competitors import _queue_competitor_lanes

        rival = Venue.objects.create(google_place_id="rival", name="Rival", places_has_details=True)
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            run = runner.start_price_check(self.restaurant)
            _queue_competitor_lanes(run, rival, 1)
        self.assertEqual(set(run.tasks.filter(venue=rival).values_list("kind", flat=True)), {"crawl"})

    def test_plan_makes_no_call_and_states_the_limits(self):
        info = services.plan(self.restaurant)
        self.assertEqual(info["discovery_calls"], 1)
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

    def test_google_sweep_adds_missed_rivals_once_and_skips_chains_of_fast_food_closed_and_far_places(self):
        from apps.market_data.services import competitors

        subject = Venue.objects.create(google_place_id="subj", name="Subject", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        competitor_set = CompetitorSet.objects.create(subject=subject, status="discovered")
        restaurant = make_restaurant(subject)
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
        found = [self.place("a", "Prime House"), self.place("b", "Burger Barn", primaryType="fast_food_restaurant"), self.place("c", "Old Grill", businessStatus="CLOSED_PERMANENTLY"),
                 self.place("d", "Far Steaks", location={"latitude": 49.5, "longitude": -122.33}), self.place("subj", "Subject")]
        tally = mock.Mock()
        with override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA, "PRICE_CHECK_SEARCHES": ["steakhouse"]}), \
                mock.patch.object(competitors, "search_text_near", return_value=(found, mock.Mock())) as search, mock.patch.object(competitors, "_accept") as accept:
            accepted = competitors._sweep(run, competitor_set, subject, set(), set(), 0, 40, 80000, tally)
            again = competitors._sweep(run, competitor_set, subject, set(), set(), 0, 40, 80000, tally)
        self.assertEqual(accepted, 1)
        self.assertEqual(again, 0)  # the sweep runs once per competitor set
        self.assertEqual(search.call_count, 1)
        self.assertEqual(accept.call_count, 1)
        entry = competitor_set.entries.get()
        self.assertEqual((entry.ai_name, entry.match_status), ("Prime House", "matched"))
        self.assertTrue(entry.reason.startswith("Google search:"))


class DishPoolTests(TestCase):
    def test_a_burger_is_compared_at_a_pub_even_though_the_pub_is_not_a_steakhouse_peer(self):
        Ingredient.objects.create(name="beef", category="protein")
        subject = venue_with_menu("subj", [("Specialty", "Prime Burger", ["beef"], Decimal("22"))])
        restaurant = make_restaurant(subject)
        competitor_set = CompetitorSet.objects.create(subject=subject, status="resolved")
        pub = venue_with_menu("pub", [("Burgers", "Pub Burger", ["beef"], Decimal("16"))])
        pub.primary_type = "pub"
        pub.save()
        CompetitorEntry.objects.create(competitor_set=competitor_set, rank=1, ai_name="Pub", match_status="matched", venue=pub)
        row = services.comparison(restaurant)["result"]["dishes"][0]
        self.assertEqual((row["status"], row["median"], row["peers_with_match"]), ("compared", Decimal("16"), 1))


class AddByNameTests(TestCase):
    def test_adds_the_closest_open_place_and_remembers_it(self):
        from apps.market_data.models import CompetitorChoice

        subject = Venue.objects.create(google_place_id="subj", name="Subject", city="Mount Vernon", latitude=Decimal("48.42"), longitude=Decimal("-122.33"))
        restaurant = make_restaurant(subject)
        places = [{"id": "x1", "displayName": {"text": "Evelyn's Restaurant"}, "formattedAddress": "5 Main St", "businessStatus": "OPERATIONAL", "location": {"latitude": 48.4, "longitude": -122.3}},
                  {"id": "x2", "displayName": {"text": "Totally Different"}, "businessStatus": "OPERATIONAL"}]
        with mock.patch("apps.integrations.services.places.search_text_near", return_value=(places, mock.Mock())):
            venue = services.add_competitor(restaurant, "Evelyn's")
        self.assertEqual(venue.google_place_id, "x1")
        self.assertTrue(CompetitorChoice.objects.filter(restaurant=restaurant, venue=venue, choice="include").exists())
        with mock.patch("apps.integrations.services.places.search_text_near", return_value=([places[1]], mock.Mock())):
            with self.assertRaises(ValueError):
                services.add_competitor(restaurant, "Evelyn's")


class LaneTests(TestCase):
    def test_lanes_come_from_the_subjects_own_menu(self):
        from apps.market_data.models import ExtractedMenu, MenuItem
        from apps.market_data.services.competitors import discovery_prompt, menu_lanes

        subject = Venue.objects.create(google_place_id="subj", name="Subject")
        menu = ExtractedMenu.objects.create(venue=subject, input_hash="s", status="complete")
        for name in ("Prime Rib", "Prime Burger", "Steak Bite Pasta", "Sockeye Salmon"):
            MenuItem.objects.create(menu=menu, name=name, category="Entrees")
        labels = [label for label, _ in menu_lanes(subject)]
        self.assertEqual(labels, ["prime rib", "steaks", "burgers", "pasta and Italian entrees", "seafood"])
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
