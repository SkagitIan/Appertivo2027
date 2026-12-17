import hmac
import json
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from requests import Timeout

from ..models import Repair
from ..services.repairs import publish


@override_settings(
    REPAIR_SECRET="secret",
    REPAIR_PROJECT="12",
    REPAIR_ORG="example",
    REPAIR_TOKEN="token",
    REPAIR_QUEUE="example/private",
)
class RepairTests(TestCase):
    def send(self, key=b"secret", rule="codex-new", **changes):
        event = {
            "project": 12,
            "issue_id": "123",
            "level": "error",
            "release": "a" * 40,
            "tags": [["environment", "production"]],
            "metadata": {"type": "ValueError"},
            "transaction": "/private/person@example.org",
            "message": "Bearer sensitive",
            "request": {"data": "private"},
        }
        event.update(changes)
        body = json.dumps(
            {"action": "triggered", "data": {"triggered_rule": rule, "event": event}}
        ).encode()
        return self.client.post(
            reverse("sentry-repair"),
            body,
            content_type="application/json",
            HTTP_SENTRY_HOOK_RESOURCE="event_alert",
            HTTP_SENTRY_HOOK_SIGNATURE=hmac.digest(key, body, "sha256").hex(),
        ).status_code

    def test_regression_and_rule_scope(self):
        self.assertEqual(self.send(rule="unrelated"), 204)
        self.assertEqual(self.send(rule="codex-regressed"), 202)
        self.assertEqual(Repair.objects.count(), 1)

    def test_filter(self):
        self.assertEqual(self.send(key=b"wrong"), 403)
        for changes in [
            {"level": "warning"},
            {"project": 1},
            {"environment": "test"},
            {"release": "email@example.org"},
        ]:
            self.assertEqual(self.send(**changes), 204)
        self.assertFalse(Repair.objects.exists())

    @patch("apps.ops_console.services.repairs.requests.post")
    @patch("apps.ops_console.services.repairs.requests.get")
    def test_delivery(self, get, post):
        get.return_value.json.return_value = {"private": True}
        self.assertEqual(self.send(), 202)
        self.send()
        post.return_value.json.return_value = {"number": 42}
        publish()
        publish()
        post.assert_called_once()
        data = post.call_args.kwargs["json"]
        self.assertEqual(data["labels"], ["codex-fix"])
        self.assertIn("ValueError", data["body"])
        for forbidden in ("private", "example.org", "sensitive"):
            self.assertNotIn(forbidden, data["body"])
        self.assertEqual(Repair.objects.get().github_number, 42)
        self.send(release="b" * 40)
        self.assertEqual(Repair.objects.count(), 2)

    @patch("apps.ops_console.services.repairs.requests.get")
    @patch("apps.ops_console.services.repairs.requests.post", side_effect=Timeout)
    def test_lost_response(self, post, get):
        self.send()
        get.return_value.json.return_value = {"private": True}
        with self.assertRaises(Timeout):
            publish()
        Repair.objects.update(retry_at=timezone.now())
        get.return_value.json.side_effect = [
            {"private": True},
            [dict(post.call_args.kwargs["json"], number=9)],
        ]
        publish()
        post.assert_called_once()
        self.assertEqual(Repair.objects.get().github_number, 9)

    @patch("apps.ops_console.services.repairs.requests.post")
    @patch("apps.ops_console.services.repairs.requests.get")
    def test_public_queue_refused(self, get, post):
        self.send()
        get.return_value.json.return_value = {"private": False}
        with self.assertRaises(ValueError):
            publish()
        post.assert_not_called()
