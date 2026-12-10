"""The automatic report chain, the competitor-list emails and the live facts feed. Mocks only: no provider is called."""
from types import SimpleNamespace
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, AcquisitionTask, Venue
from apps.market_data.services import runner as data_runner

from . import competitive, report_chain
from .tests import make_owner

R = "apps.workspace.report_chain."


def make_run(restaurant, user, **extra):
    subject = Venue.objects.create(google_place_id="p-us", name="Max Steak House", city="Mount Vernon")
    restaurant.venue = subject
    restaurant.save()
    return AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, initiated_by=user,
                                         owner_review=True, confirmed_at=timezone.now(), **extra)


class ChainTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("owner@example.com", "Max Steak")
        self.run = make_run(self.restaurant, self.user, status=AcquisitionRun.Status.COMPLETE, report_stage="queued")
        self.rival = Venue.objects.create(google_place_id="p-rival", name="Cask Grill")

    def patches(self, menu_calls=3, review_calls=5, synth_calls=1, fits=True):
        analysis = SimpleNamespace(pk=1, status="complete", Status=SimpleNamespace(COMPLETE="complete", PARTIAL="partial"), refresh_from_db=lambda: None)
        synth_plan = {"planned_ai_calls": synth_calls, "within_cap": fits, "approx_input_tokens": 1000, "token_cap": 250000, "already_analyzed": False}
        return [
            mock.patch(R + "review_runner.competitors_for_restaurant", return_value=[self.rival]),
            mock.patch(R + "topup_reviews"),
            mock.patch(R + "match_menus"),
            mock.patch(R + "menu_ai_plan", return_value=(menu_calls, [self.rival])),
            mock.patch(R + "ai_resolve.resolve_with_ai"),
            mock.patch(R + "review_plan", return_value={"planned_ai_calls": review_calls, "call_cap": 60}),
            mock.patch(R + "review_runner.create_run", return_value=analysis),
            mock.patch(R + "review_dispatch.execute"),
            mock.patch(R + "synthesis_runner.plan", return_value=synth_plan),
            mock.patch(R + "synthesis_runner.create_run", return_value=SimpleNamespace(pk="s1", status="complete", Status=SimpleNamespace(COMPLETE="complete"), findings=[1, 2], dropped=[3], notes=[], refresh_from_db=lambda: None)),
            mock.patch(R + "synthesis_dispatch.execute"),
        ]

    def run_chain(self, **kw):
        stack = self.patches(**kw)
        mocks = [p.start() for p in stack]
        self.addCleanup(lambda: [p.stop() for p in stack])
        report_chain.build(self.run.pk)
        self.run.refresh_from_db()
        return mocks

    def test_runs_every_step_in_order_then_emails_once(self):
        topup, match, plan_ai, resolve, rplan, rcreate, rexec, splan, screate, sexec = self.run_chain()[1:]
        self.assertEqual(self.run.report_stage, "done")
        resolve.assert_called_once_with(self.rival)
        rexec.assert_called_once()
        sexec.assert_called_once_with("s1")
        self.assertEqual(screate.call_args.kwargs["open_prompt"], True)
        self.assertEqual([m.subject for m in mail.outbox], ["Your competitive analysis is ready"])
        report_chain.build(self.run.pk)  # a second call does nothing
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(REPORT_CHAIN={"ENABLED": True, "MAX_TOTAL_AI_CALLS": 2})
    def test_steps_over_the_ceiling_are_skipped_and_noted_but_the_owner_is_still_told(self):
        _, _, _, resolve, _, _, rexec, _, _, sexec = self.run_chain()[1:]
        resolve.assert_not_called()
        rexec.assert_not_called()
        sexec.assert_called_once()  # the one synthesis call still fits
        self.assertIn("Menu AI pass skipped", self.run.report_note)
        self.assertIn("Review analysis skipped", self.run.report_note)
        self.assertEqual(len(mail.outbox), 1)

    def test_synthesis_over_the_token_limit_is_skipped(self):
        sexec = self.run_chain(fits=False)[-1]
        sexec.assert_not_called()
        self.assertIn("Standout findings skipped", self.run.report_note)

    def test_a_crash_still_finishes_and_emails(self):
        stack = self.patches()
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch(R + "match_menus", side_effect=RuntimeError("boom")):
            report_chain.build(self.run.pk)
        self.run.refresh_from_db()
        self.assertEqual(self.run.report_stage, "done")
        self.assertIn("Stopped early", self.run.report_note)
        self.assertEqual(len(mail.outbox), 1)


class HookTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("owner@example.com", "Max Steak")

    def finish(self):
        run = make_run(self.restaurant, self.user)
        with self.captureOnCommitCallbacks(execute=True):
            data_runner.refresh_run(run)
        run.refresh_from_db()
        return run

    @override_settings(MARKET_DATA={"DISPATCH": "queue"})
    def test_finished_owner_run_is_queued_for_the_chain_with_two_watchdogs_and_not_emailed_yet(self):
        with mock.patch("apps.market_data.services.menu_upload.menu_is_weak", return_value=False), \
                mock.patch("procrastinate.contrib.django.app.configure_task") as configure:
            run = self.finish()
        self.assertEqual(run.report_stage, "queued")
        self.assertEqual([c.kwargs.get("schedule_in") for c in configure.call_args_list], [None, {"minutes": 20}, {"minutes": 60}])
        self.assertEqual(mail.outbox, [])

    @override_settings(MARKET_DATA={"DISPATCH": "queue"})
    def test_without_a_solid_menu_the_owner_is_asked_for_it_and_the_chain_waits(self):
        with mock.patch("procrastinate.contrib.django.app.configure_task") as configure:
            run = self.finish()
        self.assertEqual(run.report_stage, "needs_menu")
        configure.assert_not_called()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Upload your menu", mail.outbox[0].body)

    @override_settings(MARKET_DATA={"DISPATCH": "queue"}, REPORT_CHAIN={"ENABLED": False, "MAX_TOTAL_AI_CALLS": 100})
    def test_with_the_chain_off_the_owner_is_emailed_as_before(self):
        run = self.finish()
        self.assertEqual(run.report_stage, "")
        self.assertEqual(len(mail.outbox), 1)


class ListEmailTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("owner@example.com", "Max Steak")
        self.run = make_run(self.restaurant, self.user)
        self.run.confirmed_at = None
        self.run.save()

    @override_settings(MARKET_DATA={"DISPATCH": "queue", "LIST_REMINDER_HOURS": 24})
    def test_list_ready_email_once_and_one_reminder_scheduled(self):
        with mock.patch("procrastinate.contrib.django.app.configure_task") as configure, self.captureOnCommitCallbacks(execute=True):
            data_runner.notify_list_ready(self.run)
            data_runner.notify_list_ready(self.run)
        self.assertEqual([m.subject for m in mail.outbox], ["Check your competitor list"])
        configure.assert_called_once_with("market_data.remind_competitor_list", queue="default", schedule_in={"hours": 24})
        configure.return_value.defer.assert_called_once_with(run_id=self.run.pk)

    def test_reminder_only_while_the_list_is_unchecked_and_only_once(self):
        self.assertTrue(data_runner.remind_competitor_list(self.run.pk))
        self.assertFalse(data_runner.remind_competitor_list(self.run.pk))
        self.assertEqual([m.subject for m in mail.outbox], ["Your competitor list is waiting"])
        self.run.confirmed_at = timezone.now()
        self.run.list_reminded_at = None
        self.run.save()
        self.assertFalse(data_runner.remind_competitor_list(self.run.pk))  # confirmed: no reminder


class FactsTests(TestCase):
    def test_facts_are_the_result_lines_of_finished_collection_tasks(self):
        user, restaurant = make_owner("owner@example.com", "Max Steak")
        run = make_run(restaurant, user)
        rival = Venue.objects.create(google_place_id="p-r", name="Cask Grill")
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.MENU, venue=rival, status=AcquisitionTask.Status.SUCCEEDED,
                                       detail="48 items (complete) from 3 pages.", finished_at=timezone.now())
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.CRAWL, venue=rival, status=AcquisitionTask.Status.SUCCEEDED, detail="Saved 3 pages.", finished_at=timezone.now())
        AcquisitionTask.objects.create(run=run, kind=AcquisitionTask.Kind.REVIEWS, venue=rival, status=AcquisitionTask.Status.RUNNING, detail="x")
        self.assertEqual(competitive._facts(run), ["Cask Grill: 48 items (complete) from 3 pages."])


class PlanTests(TestCase):
    def test_dry_run_totals_the_planned_calls_and_checks_the_ceiling(self):
        user, restaurant = make_owner("owner@example.com", "Max Steak")
        make_run(restaurant, user)
        rival = Venue.objects.create(google_place_id="p-r", name="Cask Grill")
        synth = {"planned_ai_calls": 1, "within_cap": True, "approx_input_tokens": 70000, "token_cap": 250000, "already_analyzed": False}
        with mock.patch(R + "review_runner.competitors_for_restaurant", return_value=[rival]), mock.patch(R + "match_menus"), \
                mock.patch(R + "menu_ai_plan", return_value=(4, [rival])), mock.patch(R + "review_plan", return_value={"planned_ai_calls": 9, "call_cap": 60}), \
                mock.patch(R + "synthesis_runner.plan", return_value=synth):
            info = report_chain.plan(restaurant)
        self.assertEqual(info["total_ai_calls"], 14)
        self.assertTrue(info["within_ceiling"])
        with override_settings(REPORT_CHAIN={"ENABLED": True, "MAX_TOTAL_AI_CALLS": 10}), mock.patch(R + "review_runner.competitors_for_restaurant", return_value=[rival]), \
                mock.patch(R + "match_menus"), mock.patch(R + "menu_ai_plan", return_value=(4, [rival])), \
                mock.patch(R + "review_plan", return_value={"planned_ai_calls": 9, "call_cap": 60}), mock.patch(R + "synthesis_runner.plan", return_value=synth):
            self.assertFalse(report_chain.plan(restaurant)["within_ceiling"])


class ResumeAndTopupTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("owner@example.com", "Max Steak")
        self.run = make_run(self.restaurant, self.user, status=AcquisitionRun.Status.COMPLETE, report_stage="synthesis")

    def test_a_run_killed_mid_chain_is_resumed_by_a_later_call(self):
        with mock.patch(R + "_run_steps") as steps:
            report_chain.build(self.run.pk)
        steps.assert_called_once()
        self.run.refresh_from_db()
        self.assertEqual(self.run.report_stage, "done")

    def test_done_and_menu_waiting_runs_are_left_alone(self):
        for stage in ("done", "needs_menu"):
            self.run.report_stage = stage
            self.run.save()
            with mock.patch(R + "_run_steps") as steps:
                report_chain.build(self.run.pk)
            steps.assert_not_called()

    def test_a_second_worker_does_not_start_while_the_first_holds_the_lock(self):
        with mock.patch(R + "connection") as conn:
            conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (False,)
            with mock.patch(R + "_run_steps") as steps:
                report_chain.build(self.run.pk)
        steps.assert_not_called()

    def test_topup_asks_for_180_days_only_when_the_routine_window_is_thin(self):
        from datetime import timedelta

        from apps.market_data.models import VenueReview

        subject = self.run.subject
        with mock.patch(R + "backfill.run_backfill", return_value={"received": 40, "new": 35}) as fetch:
            report_chain.topup_reviews(self.run, subject)
        fetch.assert_called_once_with(subject, days=180)
        self.assertIn("40 reviews with text received", self.run.report_note)
        for n in range(30):  # enough recent reviews with text: no request
            VenueReview.objects.create(venue=subject, external_id=f"r{n}", text="great", published_at=timezone.now() - timedelta(days=5))
        with mock.patch(R + "backfill.run_backfill") as fetch:
            report_chain.topup_reviews(self.run, subject)
        fetch.assert_not_called()

    def test_competitor_topup_is_capped_and_thinnest_first(self):
        from apps.market_data.models import Venue

        rivals = [Venue.objects.create(google_place_id=f"rv{n}", name=f"Rival {n}") for n in range(8)]
        with mock.patch(R + "backfill.run_backfill", return_value={"received": 5, "new": 5}) as fetch:
            report_chain.topup_competitors(self.run, rivals)
        self.assertEqual(fetch.call_count, 5)  # MAX_COMPETITOR_TOPUPS

    def test_topup_failure_is_noted_not_fatal(self):
        with mock.patch(R + "backfill.run_backfill", side_effect=RuntimeError("no key")):
            report_chain.topup_reviews(self.run, self.run.subject)
        self.assertIn("Review top-up skipped for", self.run.report_note)


class AdminResumeTests(TestCase):
    def test_admin_action_requeues_only_interrupted_owner_runs(self):
        from django.contrib.auth import get_user_model

        user, restaurant = make_owner("owner@example.com", "Max Steak")
        stuck = make_run(restaurant, user, status=AcquisitionRun.Status.COMPLETE, report_stage="reviews")
        staff = get_user_model().objects.create_superuser(username="boss", password="pw-12345-xyz")
        self.client.force_login(staff)
        with mock.patch("procrastinate.contrib.django.app.configure_task"), self.captureOnCommitCallbacks(execute=True):
            self.client.post("/admin/market_data/acquisitionrun/", {"action": "resume_report_chain", "_selected_action": [stuck.pk]})
        stuck.refresh_from_db()
        self.assertEqual(stuck.report_stage, "queued")
        stuck.report_stage = "done"
        stuck.save()
        with mock.patch("procrastinate.contrib.django.app.configure_task") as configure, self.captureOnCommitCallbacks(execute=True):
            self.client.post("/admin/market_data/acquisitionrun/", {"action": "resume_report_chain", "_selected_action": [stuck.pk]})
        configure.assert_not_called()
