from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.ops_console import beta
from apps.ops_console.models import BetaPreview
from apps.restaurants.models import ExternalBusinessIdentity


@override_settings(OPS_TOKEN="operator", SITE_URL="https://example.org")
class BetaTests(TestCase):
    def ops(self, **args):
        return self.client.post("/ops/query/", {"action": "beta", "args": args}, content_type="application/json",
                                HTTP_AUTHORIZATION="Bearer operator").json()["result"]

    def test_private(self):
        self.assertEqual(self.client.post("/ops/query/", {"action": "beta"}, content_type="application/json").status_code, 404)
        self.assertEqual(self.client.get("/beta/123/").status_code, 404)
        self.assertEqual(self.ops()["search_calls"], 1)
        self.assertFalse(BetaPreview.objects.exists())


    def setUp(self):
        self.place = {"id": "abc", "displayName": {"text": "Cafe"}, "formattedAddress": "12 Main St"}
        with patch.object(beta.GooglePlacesService, "search_text", return_value=[self.place]):
            self.selection = self.ops(step="find", name="Cafe", address="12 Main St")[0]["selection"]

    def launch(self):
        with patch("apps.market_data.services.dispatch.enqueue") as enqueue:
            result = self.ops(step="start", selection=self.selection)
            self.assertTrue(enqueue.called)
        return BetaPreview.objects.get(pk=result["id"])

    def test_onboarding(self):
        preview = self.launch()
        user = preview.run.restaurant.created_by
        self.assertFalse(user.is_active or user.has_usable_password())
        self.assertTrue(user.email.endswith("@example.invalid"))
        self.assertFalse(ExternalBusinessIdentity.objects.exists())
        self.assertTrue(self.ops(step="start", selection=self.selection)["reused"])
        self.assertEqual(self.ops(step="status", id=preview.pk)["state"], "running")
        self.assertEqual(self.ops(step="revoke_all")["revoked"], 1)
        self.assertEqual(self.ops(step="status", id=preview.pk)["state"], "closed")

    @patch("apps.price_check.owner.report")
    def test_share(self, report):
        preview = self.launch()
        preview.run.status = "complete"
        preview.run.save()
        report.return_value = dict(working=False, rows=[], left_out=[], searched=2, below=1, inline=0, above=0)
        self.assertEqual(self.ops(step="status", id=preview.pk)["state"], "needs_review")
        report.return_value["rows"] = [dict(name="Soup", price=9, peers=[dict(venue="Bistro", dish="Chowder", price=10)])]
        link = urlsplit(self.ops(step="status", id=preview.pk)["url"])
        self.assertEqual(link.hostname, "testserver")
        path = link.path
        response = self.client.get(path)
        self.assertContains(response, "Chowder")
        self.assertNotContains(response, "@example.invalid")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.get(path[:-1] + "x/").status_code, 404)
        self.assertNotIn("_auth_user_id", self.client.session)
        BetaPreview.objects.update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(self.client.get(path).status_code, 404)
        BetaPreview.objects.update(expires_at=timezone.now() + timedelta(days=1))
        self.ops(step="revoke", id=preview.pk)
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_selection_required(self):
        with self.assertRaises(beta.signing.BadSignature):
            beta.prepare({"step": "start", "selection": self.selection + "x"})
        self.assertFalse(BetaPreview.objects.exists())

    def test_no_prices(self):
        preview = self.launch()
        preview.run.status = "partial"
        preview.run.finished_at = timezone.now() - timedelta(minutes=10)
        preview.run.save()
        self.assertEqual(self.ops(step="status", id=preview.pk)["state"], "needs_review")

    def test_rerun_preserves_report_and_retries_once(self):
        source = self.launch()
        source.run.status = "complete"
        source.run.save()
        source.snapshot = {"name": "Original"}
        source.save()
        with patch("apps.market_data.services.dispatch.enqueue"):
            new = self.ops(step="rerun", id=source.pk)
            again = self.ops(step="rerun", id=source.pk)
        self.assertEqual(new["id"], again["id"])
        self.assertNotEqual(new["run"], source.run_id)
        source.refresh_from_db()
        self.assertEqual(source.snapshot, {"name": "Original"})
        self.assertFalse(source.revoked)
