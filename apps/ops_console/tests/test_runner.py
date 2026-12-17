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

    @patch.dict("os.environ", {"GH_TOKEN": "publish", "REPAIR_QUEUE_TOKEN": "queue"})
    @patch("scripts.repair_queue.subprocess.run")
    def test_scoped_tokens(self, command):
        for args, expected in [
            (("gh", "repo", "view", "SkagitIan/Appertivo2027-repairs"), "queue"),
            (("gh", "pr", "create", "-R", repair_queue.SOURCE), "publish"),
            (("codex", "cloud", "list"), None),
        ]:
            repair_queue.run(*args)
            env = command.call_args.kwargs["env"]
            self.assertNotIn("REPAIR_QUEUE_TOKEN", env)
            self.assertEqual(env.get("GH_TOKEN"), expected)

    def test_railway_gate(self):
        import sys
        from pathlib import Path

        with (
            patch.object(
                sys, "path", [str(Path(repair_queue.__file__).parent / "railway_runner"), *sys.path]
            ),
            patch.dict(sys.modules, {"repair_queue": repair_queue}),
        ):
            import worker
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        worker.initialize(db)
        sha = "a" * 40
        body = f"https://sentry.io/organizations/example/issues/12/\nProduction error | ValueError\nRelease {sha}\nView view\nSource apps/accounts/views.py:14"
        issues = [{"number": n, "title": f"Sentry 12 / {sha}", "body": body} for n in (2, 1)]
        with (
            patch.dict("os.environ", {"REPAIR_ENABLED": "false", "REPAIR_DAILY_CAP": "9"}) as env,
            patch.object(repair_queue, "verify_private"),
            patch.object(repair_queue, "run", return_value=json.dumps(issues)) as command,
            patch.object(
                worker.local_fix, "repair", return_value="https://example.org/pr"
            ) as repair,
            patch("builtins.print"),
        ):
            worker.poll(db)
            repair.assert_not_called()
            env["REPAIR_ENABLED"] = "true"
            worker.poll(db)
            worker.poll(db)
            repair.assert_called_once_with(1, body)
            self.assertIn("comment", command.call_args_list[1].args)
            db.execute("UPDATE attempts SET day='2020-01-01'")
            worker.poll(db)
            repair.assert_called_with(2, body)
