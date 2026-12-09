"""Competitive scorecard: figures computed from saved market data, shown only to the restaurant's own organization."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.market_data.models import (
    AcquisitionRun, AcquisitionTask, ExtractedMenu, MenuItem, Region, RegionalFinding, RegionalProfile, SearchResult,
    SocialProfile, Venue, VenueReview,
)

from . import scorecard
from .tests import make_owner

NOW = timezone.now()


def venue_data(name, *, you=False, rating=4.4, count=100, menu=None, reviews=(), search=(), website="", hours=None,
               price=(20, 40), social=()):
    return {
        "id": name, "name": name, "you": you, "website": website, "rating": rating, "count": count,
        "price_lo": price[0], "price_hi": price[1], "hours": hours or [None] * 7,
        "reviews": [{"rating": r, "published_at": NOW - timedelta(days=d), "text": t, "responded": resp} for r, d, t, resp in reviews],
        "menu": menu, "search": list(search), "social": list(social),
    }


def item(name, price, category="Entree", description="", tags=()):
    return {"name": name, "category": category, "description": description, "price": price, "tags": list(tags)}


def data(venues, region=None):
    return {"as_of": NOW, "city": "Mount Vernon", "venues": venues, "region": region, "review_limit": 4, "window_days": 90}


class BuildTests(TestCase):
    def test_price_board_compares_with_rivals_median_and_skips_drinks_and_add_ons(self):
        me = venue_data("Us", you=True, menu=[item("Boneless Ribeye", 50), item("Ribeye Martini", 14, "Cocktail"), item("Add Salmon", 9)])
        a = venue_data("A", menu=[item("Ribeye Steak", 60), item("Salmon", 30)])
        b = venue_data("B", menu=[item("Bone-in ribeye", 80)])
        card = scorecard.build(data([me, a, b]))
        self.assertEqual([r["label"] for r in card["board"]], ["Ribeye"])  # salmon only matched an add-on for us
        ribeye = card["board"][0]
        self.assertEqual(ribeye["gap"], "−29%")  # 50 against the median of 60 and 80
        self.assertEqual([row["price"] for row in ribeye["rows"]], ["$80", "$60", "$50"])
        self.assertTrue(ribeye["punch"].startswith("Cheapest of 3"))

    def test_review_figures_window_cap_and_momentum(self):
        reviews = [(5, 1, "great server", True), (4, 10, "", True), (5, 20, "", False), (1, 200, "old", False)]
        me = venue_data("Us", you=True, rating=4.2, reviews=reviews)
        capped = venue_data("Busy", reviews=[(5, 2, "", False)] * 4)
        quiet = venue_data("Quiet")
        card = scorecard.build(data([me, capped, quiet]))
        rows = {r["name"]: r for r in card["league"]}
        self.assertEqual(rows["Us"]["rev90"], 3)  # the 200-day-old review is outside the window
        self.assertEqual(rows["Us"]["mom"], "+0.47")  # 4.67 recent against 4.2 all-time
        self.assertEqual(rows["Busy"]["rev90"], "4+")  # hit the review limit
        self.assertEqual(rows["Quiet"]["rev90"], "—")  # nothing collected
        self.assertIn("Busy", card["notes"]["capped"])

    def test_found_online_reads_page_one_hosts(self):
        me = venue_data("Us", you=True, website="https://www.us.com/", search=["https://us.com/menu", "https://www.instagram.com/us/", "https://www.opentable.com/us"])
        other = venue_data("Them", search=["https://www.yelp.com/biz/them"])
        card = scorecard.build(data([me, other]))
        mine = next(r for r in card["online_rows"] if r["you"])
        self.assertEqual([c["on"] for c in mine["cells"]], [True, True, False, False, False, True, False])

    def test_hours_from_google_periods_handle_past_midnight(self):
        periods = [{"open": {"day": 1, "hour": 16, "minute": 0}, "close": {"day": 2, "hour": 1, "minute": 30}}]
        week = scorecard._hours_from_periods(periods)
        self.assertEqual(week[0], [(16.0, 25.5)])  # Monday, closing 1:30 am
        self.assertIsNone(week[6])

    def test_interests_board_uses_sourced_findings_trends_and_google_flags(self):
        region = {"city": "Mount Vernon", "summary": "A hub for Skagit County.", "trade_area": ["Burlington"], "findings": [
            {"section": "identity", "title": "Salmon barbecue", "detail": "", "dishes": ["alder-grilled salmon", "coleslaw"], "venues": [],
             "months": [4, 5], "evidence_date": "", "sources": 2, "basis": "sourced"},
            {"section": "identity", "title": "Guess", "detail": "", "dishes": ["huckleberries"], "venues": [], "months": [],
             "evidence_date": "", "sources": 0, "basis": "inferred"},
        ]}
        me = venue_data("Us", you=True, menu=[item("Sockeye Salmon", 39), item("House Salad", 9, description="applewood smoked bacon, miso dressing")])
        me["attributes"] = {"menuForChildren": True}
        a = venue_data("A", menu=[item("Skagit Valley Salad", 12), item("Rigatoni al Salmone", 30), item("Huckleberry pie", 9),
                                  item("Wood-Fired Pizza", 18), item("Chicken Tenders", 8, category="Kids")])
        b = venue_data("B", menu=[item("Salmon Salad", 18), item("Local Oysters", 20), item("Smoked Brisket", 24),
                                  item("Grilled Cheese", 7, category="Kids Menu")])
        card = scorecard.build(data([me, a, b], region))
        sig = card["signatures"]
        labels = [c["label"] for c in sig["columns"]]
        self.assertEqual(set(labels[:2]), {"Salmon", "Local / place name"})  # local research first; the inferred finding adds nothing
        self.assertNotIn("Huckleberries", labels)
        self.assertNotIn("Coleslaw", labels)  # only a finding's lead dish counts
        self.assertIn("Wood-fired & smoked", labels)
        self.assertNotIn("Global flavors", labels)  # a miso dressing isn't a global dish
        mine = dict(zip(labels, sig["rows"][0]["cells"]))
        self.assertEqual(mine["Salmon"]["mark"], 1)
        self.assertEqual(mine["Kids' menu"]["mark"], "✓")  # from the Google listing
        self.assertTrue(mine["Wood-fired & smoked"]["gap"])  # both rivals have it, we don't
        self.assertIn("wood-fired", sig["punch"])
        self.assertEqual(card["calendar"]["bands"][0]["name"], "Salmon barbecue")

    def test_board_uses_ai_tags_sourced_interests_and_review_mentions(self):
        region = {"city": "Mount Vernon", "summary": "", "trade_area": [], "findings": [
            {"section": "local_interest", "title": "Oysters", "detail": "Samish Bay oyster farms.", "dishes": ["oyster"], "venues": [],
             "months": [], "evidence_date": "", "sources": 2, "basis": "sourced", "kind": "ingredient"},
            {"section": "local_interest", "title": "Tulip-season brunch", "detail": "", "dishes": ["tulip"], "venues": [],
             "months": [4], "evidence_date": "", "sources": 0, "basis": "inferred", "kind": "trend"},
        ]}
        oyster_talk = [(5, d, "the oysters were perfect", False) for d in range(1, 7)]
        me = venue_data("Us", you=True, menu=[item("Ribeye", 40), item("Mac and cheese", 9, tags=["comfort_food"])], reviews=oyster_talk)
        me["tagged"] = True
        # Tagged menus trust the tags, not the words: "Chef's Burger" counts as comfort food only because the model said so.
        a = venue_data("A", menu=[item("Chef's Burger", 18, tags=["comfort_food"]), item("Oysters on the half shell", 20),
                                  item("Wood-Fired Pizza", 16)])
        a["tagged"] = True
        b = venue_data("B", menu=[item("Pot Roast", 22, tags=["comfort_food"]), item("Baked oysters", 19)])
        b["tagged"] = True
        sig = scorecard.build(data([me, a, b], region))["signatures"]
        labels = [c["label"] for c in sig["columns"]]
        self.assertIn("Oysters", labels)
        self.assertNotIn("Tulip-season brunch", labels)  # unsourced interests stay out
        self.assertNotIn("Wood-fired & smoked", labels)  # untagged words don't count on a tagged menu
        mine = dict(zip(labels, sig["rows"][0]["cells"]))
        self.assertEqual(mine["Comfort food"]["mark"], 1)
        self.assertTrue(mine["Oysters"]["gap"])
        oysters = labels.index("Oysters")
        self.assertEqual(sig["mentions"][oysters]["n"], 6)
        self.assertEqual(sig["review_count"], 6)
        self.assertEqual((sig["tagged"], sig["readable"]), (3, 3))
        self.assertIn("Guests bring up oysters in 6 reviews", sig["punch"])


class CompetitivePageTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("owner@example.com", "Max Steak")
        subject = Venue.objects.create(google_place_id="p-us", name="Max Steak House", city="Mount Vernon",
                                       places_normalized={"rating": 4.2, "user_rating_count": 1010})
        rival = Venue.objects.create(google_place_id="p-them", name="Cask Grill", city="Mount Vernon",
                                     places_normalized={"rating": 4.5, "user_rating_count": 246})
        run = AcquisitionRun.objects.create(organization=self.restaurant.organization, restaurant=self.restaurant, subject=subject,
                                            status=AcquisitionRun.Status.COMPLETE, finished_at=timezone.now())
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.DETAILS, venue=rival, status=AcquisitionTask.Status.SUCCEEDED)
        for venue, price in ((subject, "50"), (rival, "68")):
            menu = ExtractedMenu.objects.create(venue=venue, input_hash="h", status=ExtractedMenu.Status.COMPLETE)
            MenuItem.objects.create(menu=menu, name="Ribeye", price_min=Decimal(price))
            VenueReview.objects.create(venue=venue, external_id=f"r-{venue.pk}", rating=5, text="lovely server",
                                       published_at=timezone.now() - timedelta(days=3))
        SearchResult.objects.create(venue=rival, query="q", engine="google", position=1, link="https://www.instagram.com/cask/", fetched_at=timezone.now())
        SocialProfile.objects.create(venue=subject, platform="instagram", handle="maxsteak", url="https://www.instagram.com/maxsteak/",
                                     source="website", found_at=timezone.now())
        region = Region.objects.create(city="Mount Vernon")
        profile = RegionalProfile.objects.create(region=region, area_summary="Skagit County hub.")
        RegionalFinding.objects.create(profile=profile, position=1, section="recent_change", title="Cask Grill opened downtown",
                                       venues_named=["Cask Grill"], evidence_date="Feb 2026", source_urls=["https://a", "https://b"], basis="sourced")

    def test_owner_sees_scorecard_built_from_saved_data(self):
        self.client.force_login(self.user)
        response = self.client.get("/app/competitive-analysis/")
        self.assertContains(response, "Max Steak House vs. 1 local restaurants")
        self.assertContains(response, "Price board · 1 dishes you share with rivals")
        self.assertContains(response, "Cask Grill opened downtown")
        self.assertContains(response, "−26%")  # 50 against 68
        self.assertNotContains(response, "Self-serve analysis is not open yet.")

    def test_league_sort_by_column(self):
        self.client.force_login(self.user)
        response = self.client.get("/app/competitive-analysis/?sort=count")
        self.assertContains(response, 'class="sc-th on" href="?sort=count#league"')

    def test_other_organizations_never_see_the_scorecard(self):
        other, _ = make_owner("other@example.com", "Other Place")
        self.client.force_login(other)
        response = self.client.get("/app/competitive-analysis/")
        self.assertNotContains(response, "Max Steak House")
        self.assertContains(response, "Self-serve analysis is not open yet.")

    def test_unfinished_run_is_not_shown(self):
        AcquisitionRun.objects.update(status=AcquisitionRun.Status.RUNNING)
        self.client.force_login(self.user)
        self.assertContains(self.client.get("/app/competitive-analysis/"), "Self-serve analysis is not open yet.")
