from decimal import Decimal
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.models import BillingAccount
from apps.market_data.models import AcquisitionRun, CompetitorSet
from apps.monitoring import api, checks, delta
from apps.monitoring.models import MonitorCheck
from apps.price_check.tests.test_owner import owner_with_venue


def dish(name="Burger", price="14", median="15", peers=(("Pub A", "15"), ("Pub B", "15")), position="below"):
    return {"name": name, "price": price, "median": median, "low": "12", "high": "18", "position": position,
            "peers": [{"venue": v, "dish": name, "price": p} for v, p in peers]}


def snap(*dishes):
    return {"dishes": list(dishes), "places": sorted({p["venue"] for d in dishes for p in d["peers"]})}


class DeltaTests(TestCase):
    def test_rival_price_changes_and_typical_moves(self):
        old = snap(dish())
        new = snap(dish(median="16", peers=(("Pub A", "17"), ("Pub B", "15")), position="below"))
        result = delta.compare(old, new)
        texts = [m["text"] for m in result["moves"]]
        self.assertIn("Pub A raised Burger from $15 to $17.", texts)
        self.assertIn("Typical price for Burger went up $1, from $15 to $16.", texts)
        self.assertEqual(result["dishes"]["burger"]["dir"], "up")
        self.assertEqual(result["dishes"]["burger"]["text"], "Typical up $1 to $16")

    def test_small_moves_are_noise(self):
        result = delta.compare(snap(dish()), snap(dish(median="15.10", peers=(("Pub A", "15.10"), ("Pub B", "15")))))
        self.assertEqual(result["moves"], [])
        self.assertFalse(result["has_changes"])
        self.assertEqual(result["dishes"]["burger"]["dir"], "flat")

    def test_position_new_and_gone_places_and_dishes(self):
        old = snap(dish(), dish("Pasta", "16", "16", (("Trat", "16"),), "in_line"))
        new = snap(dish(price="16", position="above", median="15", peers=(("Pub A", "15"), ("Pub C", "15"))), dish("Salad", "9", "9", (("Cafe", "9"),), "in_line"))
        result = delta.compare(old, new)
        types = {m["type"] for m in result["moves"]}
        self.assertTrue({"own", "position", "new_dish", "dropped_dish", "new_rival", "gone_rival"} <= types)
        self.assertEqual(result["new_rivals"], ["Cafe", "Pub C"])
        self.assertEqual(result["dishes"]["salad"]["dir"], "new")

    def test_snapshot_from_page_rows(self):
        rows = [{"name": "Burger", "price": Decimal("14"), "median": Decimal("15"), "low": Decimal("12"), "high": Decimal("18"), "position": "below",
                 "peers": [{"venue": "Pub A", "dish": "Burger", "price": Decimal("15")}, {"venue": "X", "dish": "Burger", "price": None}]}]
        out = delta.snapshot_from_rows(rows, {"Pub A"})
        self.assertEqual(out["dishes"][0]["peers"], [{"venue": "Pub A", "dish": "Burger", "price": "15"}])


@override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA, "DISPATCH": "inline"})
class CheckTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.org = self.restaurant.organization
        BillingAccount.objects.create(organization=self.org, monitoring_status="active")
        self.first = snap(dish())
        self.second = snap(dish(median="16", peers=(("Pub A", "17"), ("Pub B", "15"))))
        self.snapshots = [self.first, self.second]
        patch = mock.patch.object(checks, "take_snapshot", side_effect=lambda r: (self.snapshots.pop(0), {}))
        patch.start()
        self.addCleanup(patch.stop)

    def start(self, kind=MonitorCheck.Kind.ON_DEMAND, **kw):
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            return checks.start_check(self.restaurant, kind, user=self.user, **kw)

    def test_needs_the_monthly_plan(self):
        BillingAccount.objects.update(monitoring_status="none")
        with self.assertRaisesMessage(checks.Refused, "monthly plan"):
            self.start()

    def test_start_makes_a_baseline_a_recrawl_run_and_expires_the_competitor_sweep(self):
        from apps.market_data.services.competitors import SWEEP_VERSION

        sweep = CompetitorSet.objects.create(subject=self.venue, status="resolved", prompt_version=SWEEP_VERSION, expires_at=timezone.now() + timezone.timedelta(days=20))
        check = self.start()
        self.assertEqual(MonitorCheck.objects.filter(kind="baseline", status="complete").count(), 1)
        self.assertTrue(check.run.recrawl)
        self.assertEqual(check.run.kind, "price")
        sweep.refresh_from_db()
        self.assertLessEqual(sweep.expires_at, timezone.now())

    def test_start_expires_adaptive_competitor_sweeps_too(self):
        from apps.market_data.services.competitors import ADAPTIVE_SWEEP_VERSION

        sweep = CompetitorSet.objects.create(subject=self.venue, status="resolved", prompt_version=ADAPTIVE_SWEEP_VERSION, expires_at=timezone.now() + timezone.timedelta(days=20))
        self.start()
        sweep.refresh_from_db()
        self.assertLessEqual(sweep.expires_at, timezone.now())

    def test_one_check_at_a_time_and_a_weekly_limit_for_owner_checks(self):
        check = self.start()
        with self.assertRaisesMessage(checks.Refused, "already running"):
            self.start()
        check.status = "complete"
        check.save()
        AcquisitionRun.objects.update(status="complete")
        self.start()
        MonitorCheck.objects.update(status="complete")
        AcquisitionRun.objects.update(status="complete")
        with self.assertRaisesMessage(checks.Refused, "this week"):
            self.start()
        self.start(kind=MonitorCheck.Kind.WEEKLY)  # the weekly one is not limited

    def test_finish_waits_while_the_run_is_working_then_stores_delta_and_emails(self):
        check = self.start()
        self.assertEqual(check.run.status, "running")
        with mock.patch.object(checks, "queue_finish") as again:
            checks.finish(check.pk)
            again.assert_called_once()
        check.refresh_from_db()
        self.assertEqual(check.status, "running")
        AcquisitionRun.objects.update(status="complete")
        mail.outbox.clear()
        checks.finish(check.pk)
        check.refresh_from_db()
        self.assertEqual(check.status, "complete")
        self.assertTrue(check.delta["has_changes"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Pub A raised Burger", mail.outbox[0].body)
        self.assertIn("changes near", mail.outbox[0].subject)
        self.assertIsNotNone(check.emailed_at)

    def test_nothing_moved_still_emails(self):
        self.snapshots = [self.first, self.first]
        check = self.start()
        AcquisitionRun.objects.update(status="complete")
        mail.outbox.clear()
        checks.finish(check.pk)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("no price changes", mail.outbox[0].subject)

    def test_a_blocked_run_fails_the_check_and_keeps_the_last_list(self):
        check = self.start()
        AcquisitionRun.objects.update(status="blocked", blocked_reason="Google quota")
        checks.finish(check.pk)
        check.refresh_from_db()
        self.assertEqual(check.status, "failed")
        self.assertIn("blocked", check.note)

    def test_gives_up_after_too_long(self):
        check = self.start()
        MonitorCheck.objects.update(started_at=timezone.now() - timezone.timedelta(hours=9))
        checks.finish(check.pk)
        check.refresh_from_db()
        self.assertEqual(check.status, "failed")

    def test_weekly_starts_only_active_monitoring_organizations(self):
        other_user, other_restaurant, _ = owner_with_venue("b@example.com", "Cafe Two", place_id="two")
        with mock.patch("apps.market_data.services.dispatch.enqueue"):
            started = checks.weekly()
        self.assertEqual(started, 1)
        self.assertTrue(MonitorCheck.objects.filter(restaurant=self.restaurant, kind="weekly").exists())
        self.assertFalse(MonitorCheck.objects.filter(restaurant=other_restaurant).exists())

    def test_page_state_gives_trends_after_a_check(self):
        check = self.start()
        AcquisitionRun.objects.update(status="complete")
        checks.finish(check.pk)
        state = api.page_state(self.restaurant)
        self.assertTrue(state["active"])
        self.assertEqual(api.trend_for(state["trends"], "burger")["dir"], "up")
        self.assertEqual(len(state["moves"]), 2)


class PageTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.client.force_login(self.user)

    def test_owner_without_the_plan_sees_an_invitation_not_the_button(self):
        page = self.client.get("/app/price-check/").content.decode()
        self.assertNotIn("Check again now", page)
        self.assertEqual(self.client.post("/app/price-check/recheck/", follow=True).status_code, 200)
        self.assertFalse(MonitorCheck.objects.exists())

    def test_recheck_is_refused_without_the_plan(self):
        response = self.client.post("/app/price-check/recheck/", follow=True)
        self.assertContains(response, "part of the monthly plan")

    def test_changes_and_arrows_show_on_the_list(self):
        from apps.market_data.models import CompetitorChoice, Venue
        from apps.price_check import llm_match
        from apps.price_check.models import PriceMatch
        from apps.price_check.tests.test_owner import menu_for

        BillingAccount.objects.create(organization=self.restaurant.organization, monitoring_status="active")
        menu_for(self.venue, [("Boneless Ribeye", 50)])
        rival = Venue.objects.create(google_place_id="o", name="Only One", latitude=Decimal("48.43"), longitude=Decimal("-122.33"))
        menu_for(rival, [("Ribeye", 70)])
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")
        answer = {"dishes": [{"owner_row": "S.1", "owner_dish": "Boneless Ribeye", "note": "", "matches": [{"row": "V1.1", "match": "exact", "reason": "same cut"}]}]}
        PriceMatch.objects.create(restaurant=self.restaurant, input_hash=llm_match.input_hash(self.restaurant), status="complete", answer=answer)
        MonitorCheck.objects.create(restaurant=self.restaurant, kind="weekly", status="complete", finished_at=timezone.now(), snapshot={"dishes": [], "places": []},
                                    delta={"dishes": {"boneless ribeye": {"dir": "up", "text": "Typical up $2 to $70"}},
                                           "moves": [{"type": "rival", "text": "Only One raised Ribeye from $68 to $70."}], "has_changes": True})
        page = self.client.get("/app/price-check/").content.decode()
        self.assertNotIn("Check again now", page)
        self.assertNotIn("/app/monitoring/", page)  # the weekly monitoring page was removed
        self.assertIn("Only One raised Ribeye from $68 to $70.", page)
        self.assertIn("▲ Typical up $2 to $70", page)
        self.assertEqual(self.client.get("/app/monitoring/").status_code, 404)


class CommandTests(TestCase):
    def test_dry_run_starts_nothing(self):
        from django.core.management import call_command

        user, restaurant, _ = owner_with_venue()
        with mock.patch("apps.monitoring.checks.services.plan", return_value={"subject": "x"}):
            call_command("monitor_check", "--restaurant", str(restaurant.pk), stdout=mock.Mock())
        self.assertFalse(MonitorCheck.objects.exists())
