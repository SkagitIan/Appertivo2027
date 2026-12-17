import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from scripts import repair_queue


class RunnerTests(TestCase):
    @patch("scripts.repair_queue.publish", return_value="https://example.org/pr")
    @patch("scripts.repair_queue.run")
    def test_preview_submit_poll_notify_and_cap(self, run, publish):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        args = (db, "owner/private", "bot", "env", "reviewer")
        issues = json.dumps(
            [{"number": i, "title": "Sentry 3 / " + "a" * 40, "body": "report"} for i in (2, 1)]
        )
        run.side_effect = [
            issues,
            issues,
            "https://example.org/task_123",
            '{"tasks":[{"id":"task_123","status":"ready"}]}',
            "",
            issues,
        ]
        with patch("builtins.print"):
            repair_queue.tick(*args, False, 1)
            self.assertEqual(run.call_count, 1)
            repair_queue.tick(*args, True, 1)
            self.assertIn("development", run.call_args.args)
            repair_queue.tick(*args, True, 1)
            publish.assert_called_once_with("task_123", "reviewer")
            self.assertIn("@reviewer", run.call_args.args[-1])
            repair_queue.tick(*args, True, 1)
        self.assertEqual(
            db.execute("SELECT number, pr FROM jobs").fetchall(), [(1, "https://example.org/pr")]
        )

    @patch("scripts.repair_queue.run")
    def test_create_private_queue(self, run):
        run.side_effect = ["[]", "", '{"isPrivate":true}', "[]", ""]
        repair_queue.setup_queue("owner/private")
        self.assertIn("--private", run.call_args_list[1].args)
        self.assertIn("codex-fix", run.call_args.args)

    @patch("scripts.repair_queue.run", return_value='{"isPrivate":false}')
    def test_public_queue(self, run):
        with self.assertRaises(ValueError):
            repair_queue.verify_private("owner/public")
