from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Organization, User
from apps.market_data.models import CrawlSnapshot, ExtractedMenu, MenuItem, Venue, WebPage, WebsiteEmail
from apps.market_data.services.crawl import store_pages
from apps.prospects import build, send, sweep
from apps.prospects.models import DoNotContact, Prospect
from apps.prospects.scoring import score_venue
from apps.restaurants.models import Restaurant

ADDRESS = {**__import__("django.conf", fromlist=["settings"]).settings.PROSPECTS, "POSTAL_ADDRESS": "1 Main St, Mount Vernon, WA 98273"}


def venue(place="v1", name="Cask Room", **extra):
    defaults = dict(google_place_id=place, name=name, website="https://cask-room.com", latitude=Decimal("48.42"), longitude=Decimal("-122.33"), primary_type="restaurant", business_status="OPERATIONAL")
    defaults.update(extra)
    return Venue.objects.create(**defaults)


def menu(v):
    return ExtractedMenu.objects.create(venue=v, input_hash=f"h{v.pk}", status=ExtractedMenu.Status.COMPLETE)


def row(name, price, median, peers=4, position=None):
    gap = price - median
    return {"name": name, "price": price, "median": median, "low": median - 3, "high": median + 4, "position": position or ("below" if gap < 0 else "above"), "gap": gap,
            "gap_pct": round(abs(gap) / median * 100, 1), "peer_count": peers, "basis": "exact",
            "peers": [{"price": median + i, "miles": 1.0 + i, "similar": False} for i in range(peers)]}


ROWS = [row("Ribeye", 29.0, 42.0), row("Fish Tacos", 18.0, 16.0), row("Burger", 15.0, 15.5, position="in_line"), row("Pasta", 20.0, 19.0), row("Salmon", 31.0, 30.0)]


class BuildTests(TestCase):
    def test_a_solid_gap_makes_a_draft_with_a_true_subject_and_one_anonymous_page(self):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            p = build.build(v)
        self.assertEqual(p.status, Prospect.Status.DRAFT)
        self.assertEqual(p.hook, "Ribeye")
        self.assertEqual(p.subject, "Your Ribeye is $13 below the median of 4 nearby places")
        self.assertIn("$42", p.body)
        self.assertIn(f"/p/{p.slug}/", p.body)
        self.assertNotIn("Cask Room Rival", p.body)
        self.assertTrue(p.slug.startswith("cask-room-"))

    def test_no_solid_gap_means_no_email_is_drafted(self):
        v = venue()
        menu(v)
        close = [row("Ribeye", 41.0, 42.0), row("Burger", 15.0, 15.5)]  # under $2 or under 8 percent
        with mock.patch.object(build, "comparison", return_value=(close, 6)):
            p = build.build(v)
        self.assertEqual(p.status, Prospect.Status.NO_HOOK)
        self.assertEqual(p.subject, "")

    def test_a_huge_gap_is_never_a_hook_because_it_is_probably_a_bad_match(self):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=([row("Soup", 5.0, 14.0)], 6)):
            self.assertEqual(build.build(v).status, Prospect.Status.NO_HOOK)

    def test_an_approved_prospect_is_not_rewritten_by_a_later_build(self):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            p = build.build(v)
            p.status, p.subject = Prospect.Status.APPROVED, "My edit"
            p.save()
            self.assertEqual(build.build(v).subject, "My edit")

    @mock.patch("apps.price_check.owner.report")
    def test_owner_can_create_a_live_share_preview_without_sending_email(self, report):
        v = venue("mother", "Mother's Bistro & Bar")
        current_menu = menu(v)
        restaurant = Restaurant.objects.create(organization=Organization.objects.create(name="Mother's Bistro", slug="mothers-bistro"), name=v.name, venue=v)
        report.return_value = {
            "working": False, "searched": 6, "rows": [{
                "name": "Ribeye", "price": Decimal("29"), "median": Decimal("42"), "low": Decimal("39"), "high": Decimal("45"),
                "position": "below", "peers": [{"venue": "A", "price": Decimal("42"), "kind": "Direct", "miles": 1.0},
                                                     {"venue": "B", "price": Decimal("42"), "kind": "Direct", "miles": 1.2},
                                                     {"venue": "C", "price": Decimal("43"), "kind": "Direct", "miles": 1.4}],
            }],
        }

        prospect = build.build_pricegap_preview(restaurant)

        self.assertEqual(prospect.status, Prospect.Status.APPROVED)
        self.assertEqual(prospect.menu_id, current_menu.pk)
        self.assertIn(f"/p/{prospect.slug}/", build.public_url(prospect))
        self.assertEqual(self.client.get(f"/p/{prospect.slug}/").status_code, 200)

    def test_the_email_address_comes_from_their_own_stored_pages(self):
        v = venue()
        WebPage.objects.create(venue=v, url="https://cask-room.com/contact", url_hash="a", content_hash="b", markdown="Write info@cask-room.com or noreply@sentry.io", fetched_at=timezone.now())
        self.assertEqual(build.find_email(v), ("info@cask-room.com", "https://cask-room.com/contact"))
        self.assertEqual(set(WebsiteEmail.objects.filter(venue=v).values_list("address", flat=True)), {"info@cask-room.com", "noreply@sentry.io"})

    def test_scrape_indexes_every_email_with_page_provenance(self):
        v = venue()
        snapshot = CrawlSnapshot.objects.create(venue=v, start_url=v.website)
        store_pages(v, snapshot, [{
            "markdown": "Contact hello@cask-room.com or events@cask-room.com",
            "metadata": {"sourceURL": "https://cask-room.com/contact", "title": "Contact", "statusCode": 200},
            "links": ["mailto:reservations@cask-room.com?subject=Table", "https://cask-room.com/menu"],
        }])
        rows = WebsiteEmail.objects.filter(venue=v)
        self.assertEqual(set(rows.values_list("address", flat=True)), {"hello@cask-room.com", "events@cask-room.com", "reservations@cask-room.com"})
        self.assertEqual(rows.get(source_kind="mailto").source_url, "https://cask-room.com/contact")

    def test_score_records_menu_change_and_grounded_fit_signals(self):
        v = venue(city="Mount Vernon", places_has_details=True, places_normalized={"rating": 4.7, "user_rating_count": 200})
        WebPage.objects.create(
            venue=v, url="https://cask-room.com/about", url_hash="a", content_hash="b",
            markdown="Locally owned. We sponsor the neighborhood school fundraiser and host local artists.",
            kind="about", fetched_at=timezone.now(),
        )
        older = menu(v)
        MenuItem.objects.create(menu=older, name="Ribeye", price_min=30)
        MenuItem.objects.create(menu=older, name="Salmon", price_min=24)
        newer = ExtractedMenu.objects.create(venue=v, input_hash="new", status=ExtractedMenu.Status.COMPLETE)
        MenuItem.objects.create(menu=newer, name="Ribeye", price_min=31)
        MenuItem.objects.create(menu=newer, name="Pasta", price_min=22)
        older.extracted_at = timezone.now() - timedelta(days=60)
        older.save(update_fields=["extracted_at"])
        evaluation = score_venue(v)
        self.assertGreater(evaluation["fit"]["community"]["score"], 0)
        self.assertGreater(evaluation["menu_change"]["average_changed_pct"], 0)
        self.assertEqual(evaluation["version"], 1)

    def test_customers_and_fast_food_are_not_prospects(self):
        from apps.accounts.models import Organization
        from apps.restaurants.models import Restaurant

        a, b = venue("a", "Mine"), venue("b", "Burger Hut", primary_type="fast_food_restaurant")
        menu(a), menu(b)
        org = Organization.objects.create(name="O", slug="o")
        Restaurant.objects.create(organization=org, name="Mine", venue=a)
        self.assertEqual(sweep.candidates(), [])

    def test_the_sweep_drafts_new_restaurants_once(self):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            self.assertEqual(sweep.run()["built"], 1)
            self.assertEqual(sweep.run()["waiting"], 0)
        self.assertEqual(Prospect.objects.count(), 1)

    def test_find_best_adds_at_most_five_connection_drafts(self):
        for index in range(6):
            v = venue(f"v{index}", f"Restaurant {index}")
            menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            result = sweep.find_best(limit=5)
        self.assertEqual(result["built"], 5)
        self.assertEqual(Prospect.objects.count(), 5)

    def test_find_best_keeps_existing_drafts_in_the_connection_pool(self):
        for index in range(6):
            v = venue(f"draft{index}", f"Existing Restaurant {index}")
            menu(v)
            with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
                build.build(v)
        self.assertEqual(Prospect.objects.count(), 6)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            result = sweep.find_best(limit=5)
        self.assertEqual(result["built"], 5)
        self.assertEqual(len(result["built_ids"]), 5)

    @mock.patch("apps.prospects.build.AIGateway.generate")
    def test_ai_copy_is_grounded_and_kept_separate_until_staff_accepts_it(self, generate):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            p = build.build(v)
        url = build.public_url(p, source="email")
        generate.return_value = {
            "request_id": "ai-1", "provider": "openai", "model": "copy-model", "estimated_cost_usd": "0.01",
            "structured_output": {"hook": "Ribeye", "subject": "One Ribeye detail worth a look", "body": f"Hi,\n\nI noticed one detail on your menu.\n{url}\n\nWould you like the full list?", "why": "It is specific without overclaiming."},
        }
        suggestion = build.ai_copy(p)
        p.refresh_from_db()
        self.assertEqual(suggestion["hook"], "Ribeye")
        self.assertEqual(p.ai_copy_status, "ready")
        self.assertEqual(p.subject, "Your Ribeye is $13 below the median of 4 nearby places")
        self.assertEqual(p.ai_copy["provider"], "openai")

    @mock.patch("apps.prospects.build.AIGateway.generate")
    def test_ai_copy_rejects_unsupported_claims(self, generate):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            p = build.build(v)
        generate.return_value = {
            "structured_output": {"hook": "Ribeye", "subject": "Guaranteed savings for you", "body": build.public_url(p, source="email"), "why": ""},
        }
        with self.assertRaises(ValueError):
            build.ai_copy(p)


@override_settings(PROSPECTS=ADDRESS)
class SendTests(TestCase):
    def setUp(self):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            self.p = build.build(v)
        self.p.email = "owner@cask-room.com"
        self.p.save()

    def test_every_email_carries_the_address_and_an_unsubscribe_link(self):
        self.assertEqual(send.send_now(self.p), "")
        message = mail.outbox[0]
        self.assertIn("1 Main St", message.body)
        self.assertIn("/p/unsubscribe/", message.body)
        self.assertIn("List-Unsubscribe", message.extra_headers)
        self.p.refresh_from_db()
        self.assertEqual(self.p.status, Prospect.Status.SENT)
        self.assertTrue(self.p.events.filter(event_type="email_sent", source="app").exists())

    @override_settings(PROSPECTS={**ADDRESS, "POSTAL_ADDRESS": ""})
    def test_nothing_sends_without_a_postal_address(self):
        self.assertIn("postal address", send.send_now(self.p))
        self.assertEqual(mail.outbox, [])

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend")
    def test_nothing_sends_when_the_real_email_service_is_not_configured(self):
        self.assertIn("Email service is not configured", send.send_now(self.p))
        self.assertEqual(mail.outbox, [])

    def test_a_blocked_address_is_never_emailed(self):
        DoNotContact.objects.create(email="owner@cask-room.com")
        self.assertIn("asked not to", send.send_now(self.p))

    @override_settings(PROSPECTS={**ADDRESS, "MAX_PER_DAY": 1})
    def test_the_daily_cap_holds(self):
        other = Prospect.objects.create(venue=venue("v2", "Two"), slug="two-1", status=Prospect.Status.DRAFT, email="b@two.example.com", subject="s", body="b")
        self.assertEqual(send.send_now(self.p), "")
        self.assertIn("limit", send.send_now(other))

    def test_scheduling_spreads_them_over_days_and_skips_those_without_an_address(self):
        blank = Prospect.objects.create(venue=venue("v3", "Three"), slug="three-1", status=Prospect.Status.DRAFT, subject="s", body="b")
        many = [self.p, blank] + [Prospect.objects.create(venue=venue(f"x{i}", f"X{i}"), slug=f"x{i}-1", status=Prospect.Status.DRAFT, email=f"a{i}@x.example.com", subject="s", body="b") for i in range(3)]
        done, skipped = send.schedule(many, per_day=2)
        self.assertEqual((done, len(skipped)), (4, 1))
        days = sorted({timezone.localtime(p.scheduled_for).date() for p in Prospect.objects.filter(status=Prospect.Status.APPROVED)})
        self.assertEqual(len(days), 2)

    def test_due_emails_only_go_inside_the_sending_hours(self):
        noon = timezone.localtime().replace(hour=12, minute=0)
        self.p.status, self.p.scheduled_for = Prospect.Status.APPROVED, noon - timedelta(minutes=5)
        self.p.save()
        night = timezone.localtime().replace(hour=22, minute=0)
        self.assertEqual(send.send_due(now=night), 0)
        self.assertEqual(send.send_due(now=noon), 1)

    def test_unsubscribe_blocks_the_address(self):
        token = send.unsubscribe_url(self.p).rstrip("/").rsplit("/", 1)[1]
        self.assertContains(self.client.get(f"/p/unsubscribe/{token}/"), "Unsubscribe me")
        self.client.post(f"/p/unsubscribe/{token}/")
        self.assertTrue(DoNotContact.objects.filter(email="owner@cask-room.com").exists())
        self.p.refresh_from_db()
        self.assertEqual(self.p.status, Prospect.Status.DNC)


class PageTests(TestCase):
    def setUp(self):
        v = venue()
        menu(v)
        with mock.patch.object(build, "comparison", return_value=(ROWS, 6)):
            self.p = build.build(v)

    def test_a_draft_is_not_public(self):
        self.assertEqual(self.client.get(f"/p/{self.p.slug}/").status_code, 404)

    def test_the_live_page_shows_the_selected_dishes_and_leaks_nothing_else(self):
        self.p.status = Prospect.Status.SENT
        self.p.selected = ["Ribeye", "Fish Tacos"]
        self.p.save()
        page = self.client.get(f"/p/{self.p.slug}/")
        self.assertContains(page, "Your Ribeye sits $13 below the nearby median.")
        self.assertContains(page, "Open my full comparison")
        self.assertContains(page, "Ribeye")
        self.assertContains(page, "+3 more dishes")
        self.assertNotContains(page, "Nearby menu 1")
        for hidden in ("Burger", "Pasta", "Salmon"):
            self.assertNotContains(page, hidden)
        self.assertContains(page, "Compared with 6 nearby menus")
        self.p.refresh_from_db()
        self.assertEqual(self.p.visits, 1)

    def test_the_button_remembers_the_preview_and_signup_records_it(self):
        self.p.status = Prospect.Status.SENT
        self.p.save()
        self.client.get(f"/p/{self.p.slug}/?src=email")
        self.assertRedirects(self.client.get(f"/p/{self.p.slug}/go/"), "/signup/", fetch_redirect_response=False)
        self.client.post("/signup/", {"name": "Owner", "email": "o@cask-room.com", "password": "a-long-pass-123", "agree_to_terms": True})
        self.p.refresh_from_db()
        self.assertIsNotNone(self.p.clicked_at)
        self.assertEqual(self.p.status, Prospect.Status.SIGNED_UP)
        self.assertEqual(self.client.session.get("prospect_id"), self.p.pk)
        onboarding = self.client.get("/app/onboarding/")
        self.assertContains(onboarding, "Open your comparison.")
        self.assertContains(onboarding, "Cask Room")
        self.assertContains(onboarding, 'data-prefill-place-id="v1"')
        self.assertEqual(self.p.events.filter(event_type="preview_visited").count(), 1)
        self.assertTrue(self.p.events.filter(event_type="cta_clicked").exists())
        self.assertTrue(self.p.events.filter(event_type="signed_up").exists())

    def test_staff_pages_are_staff_only(self):
        self.assertEqual(self.client.get("/staff/prospects/").status_code, 302)
        owner = User.objects.create_user(username="owner@x.test", email="owner@x.test", password="pw-12345-abc")
        self.client.force_login(owner)
        self.assertEqual(self.client.get("/staff/prospects/").status_code, 404)
        staff = User.objects.create_user(username="staff@x.test", email="staff@x.test", password="pw-12345-abc", is_staff=True)
        self.client.force_login(staff)
        # Review drafts are discoverable across sessions. The old session-only
        # filter made the queue appear empty after returning to it later.
        self.assertContains(self.client.get("/staff/prospects/"), "Cask Room")
        self.assertContains(self.client.get(f"/staff/prospects/{self.p.pk}/"), "Open in Gmail" if self.p.email else "Dishes shown")
        self.assertEqual(self.client.get(f"/p/{self.p.slug}/").status_code, 200)  # staff can open drafts


class ZeroPriceTests(TestCase):
    def test_a_zero_price_is_a_missing_price_not_a_crash(self):
        from apps.menu_analysis.services import dish_compare

        self.assertIsNone(dish_compare._price({"price": 0}))
        self.assertIsNone(dish_compare._price({"price": Decimal("0.00")}))
