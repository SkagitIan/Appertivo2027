from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.price_check import watch
from apps.price_check.models import WatchedDish, WatchEntry, WatchSettings

from .test_owner import owner_with_venue


def row(name="Burger", price="14", median="15", position="below", peers=(("Pub A", "15"), ("Pub B", "15"))):
    return {"name": name, "price": Decimal(price), "median": Decimal(median), "position": position,
            "peers": [{"venue": v, "dish": name, "price": Decimal(p)} for v, p in peers]}


def report(*rows, left_out=(), **flags):
    return {"rows": list(rows), "left_out": [{"name": n, "reason": r} for n, r in left_out], "waiting_on_model": False, "running": False, "stale": False, **flags}


class WatchHistoryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.dish = WatchedDish.objects.create(restaurant=self.restaurant, dish_name="Burger")

    def check(self, *rows, **extra):
        WatchEntry.objects.update(checked_at=timezone.now() - timedelta(days=8))
        watch.record(self.restaurant, "scheduled", report=report(*rows, **extra))
        return self.dish.entries.first()

    def test_baseline_then_changes_past_the_thresholds(self):
        first = self.check(row())
        self.assertEqual((first.gap, first.gap_percent, first.match_count, first.alert, first.changes), (Decimal("-1"), Decimal("-6.7"), 2, False, []))
        small = self.check(row(median="15.20", peers=(("Pub A", "15.20"), ("Pub B", "15"))))
        self.assertFalse(small.alert)
        big = self.check(row(price="17", median="16", position="above", peers=(("Pub A", "17"), ("Pub C", "15"))))
        self.assertTrue(big.alert)
        text = " ".join(big.changes)
        for part in ("Moved from below to above", "median went up from $15.00 to $16.00", "Your price changed", "New match: Pub C", "No longer matched: Pub B"):
            self.assertIn(part, text)

    def test_slow_drift_is_measured_from_the_baseline(self):
        self.check(row(median="15.00"))
        self.check(row(median="15.40"))
        self.assertIn("median went up", " ".join(self.check(row(median="15.80")).changes))

    def test_unavailable_is_reported_once_and_rebuilding_saves_nothing(self):
        self.check(row())
        gone = self.check(left_out=[("Burger", "no comparable dish")])
        self.assertEqual((gone.status, gone.alert), ("unavailable", True))
        self.assertFalse(self.check(left_out=[("Burger", "no comparable dish")]).alert)
        self.assertIsNone(watch.record(self.restaurant, "scheduled", report=report(row(), waiting_on_model=True)))

    def test_adding_while_menus_are_rebuilding_still_saves_the_prices_on_screen(self):
        self.assertEqual(watch.record(self.restaurant, "added", report=report(row(), stale=True)), 1)
        self.assertEqual(self.dish.entries.get().reference_price, Decimal("15"))

    def test_daily_job_only_checks_lists_that_are_due_and_emails_when_asked(self):
        WatchSettings.objects.create(restaurant=self.restaurant, email=True)
        self.check(row())
        with mock.patch("apps.price_check.owner.report", return_value=report(row(price="17", position="above"))):
            self.assertEqual(watch.run_due(), 0)  # checked just now
            WatchEntry.objects.update(checked_at=timezone.now() - timedelta(days=7))
            self.assertEqual(watch.run_due(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Burger", mail.outbox[0].body)
        self.assertFalse(watch.email_alerts(self.restaurant))

    def test_star_archives_and_restores_the_history(self):
        self.check(row())
        self.assertEqual(watch.toggle(self.restaurant, "Burger"), (False, 0))
        self.assertEqual(WatchEntry.objects.count(), 1)
        with mock.patch("apps.price_check.owner.report", return_value=report(row())):
            self.assertEqual(watch.toggle(self.restaurant, "Burger"), (True, 1))

    def test_page_shows_the_simple_detail_and_stays_in_the_owners_account(self):
        self.check(row())
        self.client.force_login(self.user)
        url = "/app/price-check/watchlist/"
        page = self.client.get(url)
        for part in ("Last checked", "Baseline", "Email me alerts", "No change"):
            self.assertContains(page, part)
        for gone in ("Needs review", "Scan nearby", "Refresh", "Watch another dish", "Add a note", "confidence"):
            self.assertNotContains(page, gone)
        self.client.post(f"{url}settings/", {"email": "on"})
        self.assertTrue(self.restaurant.watch_settings.email)
        self.client.post(f"{url}settings/", {})
        self.restaurant.watch_settings.refresh_from_db()
        self.assertFalse(self.restaurant.watch_settings.email)
        other, _, _ = owner_with_venue("b@example.com", "Other", place_id="other")
        self.client.force_login(other)
        self.assertEqual(self.client.post(f"{url}{self.dish.pk}/remove/").status_code, 404)
        self.client.force_login(self.user)
        self.client.post(f"{url}{self.dish.pk}/remove/")
        self.assertFalse(WatchedDish.objects.exists())

    def test_simulated_change_alerts_emails_and_is_ignored_by_real_checks(self):
        self.check(row())
        WatchSettings.objects.create(restaurant=self.restaurant, email=True)
        preview = watch.simulate(self.restaurant, "burger")
        self.assertEqual((preview["ran"], len(mail.outbox), self.dish.entries.count()), (False, 0, 1))
        done = watch.simulate(self.restaurant, "Burger", run=True)
        self.assertTrue(done["emailed"])
        self.assertIn("Test alert", mail.outbox[0].body)
        self.assertEqual(watch.unseen_count(self.restaurant), 1)
        real = self.check(row())
        self.assertEqual((real.alert, real.changes), (False, []))
        self.assertEqual(watch.clear_simulations(self.restaurant), 1)

    def test_watched_dishes_join_the_competitor_search(self):
        self.assertEqual(watch.search_terms(self.venue), ["restaurants serving Burger"])
