from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, Venue
from apps.workspace import lifecycle
from apps.workspace.models import LifecycleEmail
from apps.workspace.tests import make_owner


@override_settings(LIFECYCLE_EMAILS_SINCE="2020-01-01", SITE_URL="https://x.test")
class LifecycleEmailTests(TestCase):
    def owner(self, email="a@example.com", days=2):
        user, restaurant = make_owner(email, f"Casa {email.split('@')[0]}", display_name="Ana Ruiz")
        user.date_joined = timezone.now() - timedelta(days=days)
        user.save()
        return user, restaurant

    def test_nudge_goes_to_a_one_day_old_account_with_no_activity_once(self):
        user, _ = self.owner()
        self.assertEqual(lifecycle.send_due(), [("a@example.com", "first_tool")])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Open PriceGap", mail.outbox[0].alternatives[0][0])
        self.assertIn("/unsubscribe/", mail.outbox[0].alternatives[0][0])
        self.assertEqual(lifecycle.send_due(), [])  # never twice
        self.assertTrue(LifecycleEmail.objects.filter(user=user, kind="first_tool").exists())

    def test_no_nudge_when_pricegap_was_already_used_or_account_is_too_new_or_stale(self):
        used, restaurant = self.owner("b@example.com")
        AcquisitionRun.objects.create(initiated_by=used, restaurant=restaurant, organization=restaurant.organization, kind="price", subject=Venue.objects.create(name="Cafe", google_place_id="cafe"))
        self.owner("new@example.com", days=0)
        self.owner("old@example.com", days=30)
        self.assertEqual(lifecycle.send_due(), [])

    def test_week_one_checkin_lists_activity(self):
        user, restaurant = self.owner("c@example.com", days=8)
        AcquisitionRun.objects.create(initiated_by=user, restaurant=restaurant, organization=restaurant.organization, kind="price", subject=Venue.objects.create(name="Cafe", google_place_id="cafe"))
        self.assertEqual(lifecycle.send_due(), [("c@example.com", "week_one")])
        self.assertIn("Started 1 price check", mail.outbox[0].body)

    def test_staff_unsubscribed_and_pre_launch_accounts_are_skipped(self):
        staff, _ = self.owner("s@example.com"); staff.is_staff = True; staff.save()
        off, _ = self.owner("o@example.com"); off.lifecycle_emails_off = True; off.save()
        self.assertEqual(lifecycle.send_due(), [])
        with override_settings(LIFECYCLE_EMAILS_SINCE="2099-01-01"):
            self.owner("p@example.com")
            self.assertEqual(lifecycle.send_due(), [])

    def test_dry_run_sends_nothing_and_limit_caps_a_run(self):
        self.owner("a@example.com"); self.owner("b@example.com")
        self.assertEqual(len(lifecycle.send_due(dry_run=True)), 2)
        self.assertEqual((len(mail.outbox), LifecycleEmail.objects.count()), (0, 0))
        self.assertEqual(len(lifecycle.send_due(limit=1)), 1)

    def test_unsubscribe_link_asks_first_then_turns_emails_off(self):
        user, _ = self.owner()
        url = f"/unsubscribe/{lifecycle.unsubscribe_token(user)}/"
        self.assertContains(self.client.get(url), "Yes, unsubscribe me")
        user.refresh_from_db(); self.assertFalse(user.lifecycle_emails_off)
        self.assertContains(self.client.post(url), "You are unsubscribed")
        user.refresh_from_db(); self.assertTrue(user.lifecycle_emails_off)
        self.assertEqual(lifecycle.send_due(), [])
        self.assertContains(self.client.get("/unsubscribe/garbage/"), "not valid")
