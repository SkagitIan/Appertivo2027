import json
from unittest import mock

from django.test import TestCase, override_settings

from apps.ops_console import presets, views
from apps.prompt_lab.models import LabRun
from apps.prompt_lab.services import lab


@override_settings(PROMPT_LAB={"MAX_RUNS_PER_DAY": 5, "MAX_INPUT_TOKENS": 100000, "MAX_OUTPUT_TOKENS": 48000, "TIMEOUT": 5, "DISPATCH": "inline"})
class LabOpsTests(TestCase):
    def test_start_from_text_then_rerun_on_the_same_context_with_a_new_prompt(self):
        answers = iter(["first", "second"])
        with mock.patch("apps.prompt_lab.services.lab._call", side_effect=lambda run, c: setattr(run, "output_text", next(answers))):
            one = views.lab_run({"text": "DATA", "system": "A", "instruction": "Go", "label": "v1"})
            two = views.lab_run({"parent": one["id"], "system": "B", "label": "v2"})
        self.assertTrue(one["queued"] and two["queued"])
        shown = presets.lab_show(two["id"])
        self.assertEqual((shown["status"], shown["answer"]), ("complete", "second"))
        self.assertEqual(LabRun.objects.get(pk=two["id"]).context_text, "DATA")
        self.assertEqual(len(presets.lab_list()), 2)

    def test_over_the_cap_is_refused_without_creating_a_run(self):
        with override_settings(PROMPT_LAB={"MAX_RUNS_PER_DAY": 5, "MAX_INPUT_TOKENS": 10, "MAX_OUTPUT_TOKENS": 48000, "TIMEOUT": 5, "DISPATCH": "inline"}):
            result = views.lab_run({"text": "x" * 400, "system": "s"})
        self.assertFalse(result["queued"])
        self.assertEqual(LabRun.objects.count(), 0)

    def test_append_adds_rows_after_the_parent_context(self):
        with mock.patch("apps.prompt_lab.services.lab._call", side_effect=lambda run, c: setattr(run, "output_text", "ok")):
            one = views.lab_run({"text": "DATA", "system": "A"})
            two = views.lab_run({"parent": one["id"], "append": "P1 | extra row"})
        text = LabRun.objects.get(pk=two["id"]).context_text
        self.assertTrue(text.startswith("DATA") and text.endswith("P1 | extra row"))


@override_settings(DELIVERY_BUILDER={"MAX_PER_DAY": 2, "MAX_INPUT_TOKENS": 120000, "MAX_OUTPUT_TOKENS": 16000, "TIMEOUT": 5, "DISPATCH": "inline"})
class DeliveryOpsTests(TestCase):
    def test_preview_makes_no_build_and_run_creates_one(self):
        from apps.delivery_builder.models import DeliveryBuild
        from apps.delivery_builder.services import build as service
        from apps.delivery_builder.tests.test_builder import answer, context, make_menu
        from apps.workspace.tests import make_owner

        _, restaurant = make_owner("o@example.com", "Casa Uno")
        make_menu(restaurant)
        with mock.patch.object(service, "context_for", side_effect=lambda r: context(r)), mock.patch.object(service, "AIGateway") as gateway:
            gateway.return_value.generate.return_value = {"structured_output": answer(), "usage": {}, "model": "m", "request_id": "r"}
            preview = views.delivery_build({"restaurant_id": restaurant.pk})
            self.assertFalse(preview["queued"])
            self.assertEqual(DeliveryBuild.objects.count(), 0)
            gateway.return_value.generate.assert_not_called()
            ran = views.delivery_build({"restaurant_id": restaurant.pk, "run": True})
        self.assertTrue(ran["queued"])
        shown = presets.delivery_show(ran["id"])
        self.assertEqual(shown["status"], "complete")
        self.assertEqual(shown["result"]["menu"][0]["name"], "Brisket Bowl")
