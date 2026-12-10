from django.test import TestCase, override_settings

from apps.ops_console import guard


class GuardTests(TestCase):
    def test_select_runs_and_is_capped(self):
        out = guard.run_select("select generate_series(1, 500) as n", limit=5)
        self.assertEqual(len(out["rows"]), 5)
        self.assertTrue(out["truncated"])

    def test_writes_and_tricks_are_rejected(self):
        for sql in ("delete from market_data_venue", "select 1; select 2", "select pg_read_file('/etc/passwd')",
                    "select * from accounts_user", "select 1 -- x", "select * into t from market_data_venue",
                    "with x as (select 1) delete from market_data_venue"):
            with self.assertRaises(guard.Rejected, msg=sql):
                guard.run_select(sql)

    def test_data_modifying_cte_is_rejected(self):
        with self.assertRaises(guard.Rejected):
            guard.run_select("with d as (delete from market_data_venue returning 1) select * from d")


class EndpointTests(TestCase):
    def post(self, body, token="secret"):
        return self.client.post("/ops/query/", body, content_type="application/json", headers={"Authorization": f"Bearer {token}"})

    @override_settings(OPS_TOKEN="")
    def test_off_without_token(self):
        self.assertEqual(self.post({"sql": "select 1"}).status_code, 404)

    @override_settings(OPS_TOKEN="secret")
    def test_wrong_token_is_404_and_right_token_works(self):
        self.assertEqual(self.post({"sql": "select 1"}, token="nope").status_code, 404)
        r = self.post({"sql": "select 1 as one"})
        self.assertEqual(r.json()["rows"], [[1]])
        self.assertEqual(self.post({"preset": "runs"}).json()["result"], [])
        self.assertEqual(self.post({"preset": "syntheses"}).json()["result"], [])
        self.assertEqual(self.post({"preset": "ai_calls"}).json()["result"], [])
        self.assertEqual(self.post({"sql": "drop table x"}).status_code, 400)

    @override_settings(OPS_TOKEN="secret")
    def test_resume_rejects_unknown_run(self):
        self.assertEqual(self.post({"action": "resume_report_chain", "run_id": 99999}).status_code, 400)
