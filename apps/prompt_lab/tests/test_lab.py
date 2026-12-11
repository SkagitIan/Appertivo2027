from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.market_data.models import Venue, VenueReview
from apps.prompt_lab import presentation
from apps.prompt_lab.models import LabRun
from apps.prompt_lab.services import lab
from apps.workspace.tests_staff_tools import make_world

CONTEXT = {"text": "V1 Subject | x\nR5 | 5 | 2026-01-01 Thu | Great ribs\nI9 | Mains | Ribs | 24 | smoked", "source": "pasted text", "venue": None, "competitor_ids": []}
FINDINGS = {"findings": [{"headline": "Ribs win", "subtitle": "Guests name ribs", "next_step": "Feature the ribs", "title": "Ribs win", "what_the_data_shows": "One review praises ribs",
                          "evidence_ids": ["R5", "I9"], "numbers_used": [], "why_it_matters": "x", "suggested_test": "y", "question_for_owner": "z", "confidence_level": "low",
                          "confidence_reason": "one review", "surprise_score": 4, "owner_already_knows": "likely", "why_surprising": "w"}], "numbers_needed": [], "data_gaps": []}


def caller(output=None, text="plain answer"):
    def call(message, run):
        return text, output, {"input_tokens": 10, "output_tokens": 5, "estimated_cost_usd": None}
    return call


@override_settings(PROMPT_LAB={"MAX_RUNS_PER_DAY": 3, "MAX_INPUT_TOKENS": 1000, "MAX_OUTPUT_TOKENS": 48000, "TIMEOUT": 5, "DISPATCH": "queue"})
class LabServiceTests(TestCase):
    def run_for(self, **kw):
        params = dict(system="You are helpful.", instruction="Summarize:", schema_key="none", context=CONTEXT)
        params.update(kw)
        return lab.create_run(None, **params)

    def test_message_puts_the_context_after_the_instruction_or_at_the_placeholder(self):
        self.assertEqual(lab.message_for("Do it", "DATA"), "Do it\n\nDATA")
        self.assertEqual(lab.message_for("Before {context} after", "DATA"), "Before DATA after")

    def test_a_run_makes_one_call_and_an_identical_run_makes_none(self):
        first = lab.execute(self.run_for().pk, caller=caller())
        self.assertEqual((first.status, first.ai_calls, first.output_text), ("complete", 1, "plain answer"))
        again = lab.execute(self.run_for().pk, caller=mock.Mock(side_effect=AssertionError("must not call")))
        self.assertEqual((again.status, again.ai_calls, again.cached_from_id), ("complete", 0, first.pk))

    def test_a_changed_prompt_is_a_new_call(self):
        lab.execute(self.run_for().pk, caller=caller())
        changed = lab.execute(self.run_for(system="Different.").pk, caller=caller(text="other"))
        self.assertEqual((changed.ai_calls, changed.output_text), (1, "other"))

    def test_over_the_token_cap_is_refused_before_any_call(self):
        big = {**CONTEXT, "text": "x" * 8000}
        run = lab.execute(self.run_for(context=big).pk, caller=mock.Mock(side_effect=AssertionError("must not call")))
        self.assertEqual(run.status, "failed")
        self.assertIn("limit", run.error)

    def test_daily_limit_stops_new_calls_but_not_cached_ones(self):
        for i in range(3):
            lab.execute(self.run_for(system=f"s{i}").pk, caller=caller())
        blocked = lab.execute(self.run_for(system="s9").pk, caller=mock.Mock(side_effect=AssertionError("must not call")))
        self.assertEqual(blocked.status, "failed")
        cached = lab.execute(self.run_for(system="s0").pk, caller=mock.Mock(side_effect=AssertionError("must not call")))
        self.assertEqual(cached.status, "complete")

    def test_schema_answer_without_json_fails_but_keeps_the_text(self):
        run = lab.execute(self.run_for(schema_key="open").pk, caller=caller(output=None, text="not json"))
        self.assertEqual((run.status, run.output_text), ("failed", "not json"))

    def test_estimate_is_free_and_reports_a_cached_run(self):
        done = lab.execute(self.run_for().pk, caller=caller())
        info = lab.estimate(system="You are helpful.", instruction="Summarize:", context_text=CONTEXT["text"])
        self.assertEqual(info["already_run"], done)
        self.assertEqual(LabRun.objects.count(), 1)


class PresentationTests(TestCase):
    def test_findings_render_as_cards_with_labelled_evidence_and_no_raw_json(self):
        run = LabRun(context_text=CONTEXT["text"], output_json=FINDINGS, schema_key="open")
        shown = presentation.present(run)
        self.assertEqual(shown["kind"], "findings")
        html = str(shown["blocks"]["cards"][0])
        self.assertIn("Ribs win", html)
        self.assertIn("Feature the ribs", html)
        self.assertIn("Great ribs", html)  # the chip tooltip shows what R5 points at
        self.assertNotIn("{", html)

    def test_text_is_escaped_and_formatted(self):
        run = LabRun(output_text="# Title\n- one\n- **two** <script>x</script>")
        html = str(presentation.present(run)["blocks"]["html"])
        self.assertIn("<li>", html)
        self.assertIn("<strong>two</strong>", html)
        self.assertNotIn("<script>", html)

    def test_plain_text_read_for_the_terminal(self):
        run = LabRun(output_json=FINDINGS)
        self.assertIn("Ribs win", presentation.plain_text(run))


@override_settings(PROMPT_LAB={"MAX_RUNS_PER_DAY": 5, "MAX_INPUT_TOKENS": 100000, "MAX_OUTPUT_TOKENS": 48000, "TIMEOUT": 5, "DISPATCH": "inline"})
class LabPageTests(TestCase):
    def test_owners_get_404_and_staff_can_run_and_read(self):
        owner, *_ = make_world(staff=False)
        self.client.force_login(owner)
        self.assertEqual(self.client.get(reverse("lab-home")).status_code, 404)
        self.assertEqual(self.client.post(reverse("lab-new"), {"action": "run"}).status_code, 404)
        self.client.logout()
        staff, *_ = make_world(staff=True)
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse("lab-home")), "Test a prompt")
        form = {"context_source": "text", "context_text": CONTEXT["text"], "system": "Be brief.", "instruction": "Go", "schema_key": "none", "label": "t1"}
        preview = self.client.post(reverse("lab-new"), {**form, "action": "estimate"})
        self.assertContains(preview, "no call made")
        self.assertEqual(LabRun.objects.count(), 0)
        with mock.patch("apps.prompt_lab.services.lab._call", side_effect=lambda run, c: setattr(run, "output_text", "Hello **there**") or None):
            response = self.client.post(reverse("lab-new"), {**form, "action": "run"})
        run = LabRun.objects.get()
        self.assertRedirects(response, reverse("lab-detail", args=[run.pk]))
        page = self.client.get(reverse("lab-detail", args=[run.pk]))
        self.assertContains(page, "<strong>there</strong>")
        self.assertContains(self.client.get(reverse("lab-new") + f"?from={run.pk}"), "Same context as the earlier run")

    def test_bad_custom_schema_and_missing_context_are_reported_not_crashed(self):
        staff, *_ = make_world(staff=True)
        self.client.force_login(staff)
        bad = self.client.post(reverse("lab-new"), {"action": "run", "context_source": "text", "context_text": "x", "schema_key": "custom", "custom_schema": "{nope", "system": "s"})
        self.assertContains(bad, "not valid JSON")
        empty = self.client.post(reverse("lab-new"), {"action": "run", "context_source": "text", "context_text": "", "system": "s"})
        self.assertContains(empty, "Paste some context")
        self.assertEqual(LabRun.objects.count(), 0)

    def test_compare_page_shows_the_prompt_diff(self):
        staff, *_ = make_world(staff=True)
        self.client.force_login(staff)
        a = lab.create_run(staff, context=CONTEXT, system="Be brief.", instruction="Go")
        b = lab.create_run(staff, context=CONTEXT, system="Be very brief.", instruction="Go", parent=a)
        page = self.client.get(reverse("lab-compare") + f"?a={a.pk}&b={b.pk}")
        self.assertContains(page, "Same context")
        self.assertContains(page, "very")
