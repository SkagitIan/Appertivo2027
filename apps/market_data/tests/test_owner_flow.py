"""Owner-started competitive analysis: pause for review, remembered choices, the run limit, local research at onboarding."""
from unittest.mock import patch
from django.core import mail
from django.test import override_settings

from apps.accounts.models import OrganizationMembership
from apps.market_data.models import AcquisitionRun, CompetitorChoice, Venue
from apps.market_data.services import dispatch
from apps.market_data.services.competitors import review_candidates
from apps.market_data.services.runner import confirm_competitors, owner_runs_left, start_region_research, start_run
from apps.workspace.models import ToolSelection
from apps.workspace.scorecard import latest_run

from .test_pipeline import INLINE, FakeFirecrawl, FakeRegionalGateway, PipelineTestCase


def competitor_ids(run):
    return set(run.tasks.exclude(venue=None).exclude(venue_id=run.subject_id).values_list("venue__google_place_id", flat=True))


@override_settings(MARKET_DATA=INLINE)
class OwnerReviewTests(PipelineTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.user.__class__.objects.create_user(username="owner@example.com", email="owner@example.com", password="pw")
        OrganizationMembership.objects.create(organization=self.organization, user=self.owner, role=OrganizationMembership.Role.OWNER)

    def owner_run(self):
        run = start_run(self.restaurant, user=self.owner, owner_review=True)
        dispatch.drain_inline()
        run.refresh_from_db()
        return run

    def test_run_waits_for_the_owner_and_collects_only_the_competitors_kept(self):
        with self.patches():
            run = self.owner_run()
            self.assertEqual(run.status, AcquisitionRun.Status.RUNNING)  # subject work is done; it waits for the owner
            self.assertTrue(run.awaiting_review)
            self.assertEqual(competitor_ids(run), set())  # nothing paid for on competitors yet
            names = [venue.name for venue, _ in review_candidates(run)]
            self.assertEqual(set(names), {"Rival Grill", "Second Rival"})  # closed and far-away places never reach the list
            keep = [venue.pk for venue, _ in review_candidates(run) if venue.name != "Second Rival"]
            confirm_competitors(run, keep, user=self.owner)
            dispatch.drain_inline()
        run.refresh_from_db()
        self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE, list(run.tasks.values_list("kind", "status", "error")))
        self.assertEqual(competitor_ids(run), {"place-rival"})
        self.assertTrue(CompetitorChoice.objects.filter(restaurant=self.restaurant, venue__google_place_id="place-second",
                                                        choice=CompetitorChoice.Choice.EXCLUDE).exists())
        self.assertEqual([m.subject for m in mail.outbox], ["Check your competitor list", "Your competitive analysis is ready"])
        self.assertEqual(mail.outbox[0].to, ["owner@example.com"])

    def test_later_runs_leave_out_removed_competitors_and_include_owner_additions(self):
        added = Venue.objects.create(google_place_id="place-added", name="Owner's Pick")
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=added, choice=CompetitorChoice.Choice.INCLUDE)
        mine = Venue.objects.create(google_place_id="place-second", name="Second Rival")
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=mine, choice=CompetitorChoice.Choice.EXCLUDE)
        with self.patches():
            run = self.run_pipeline()  # a staff run: no review step, choices still apply
        self.assertEqual(competitor_ids(run), {"place-rival", "place-added"})

    def test_list_is_capped(self):
        with self.patches(), override_settings(MARKET_DATA={**INLINE, "MAX_OWNER_COMPETITORS": 1}):
            run = self.owner_run()
            self.assertEqual(len(review_candidates(run)), 1)

    def test_one_owner_run_per_30_days_and_staff_runs_dont_count(self):
        with self.patches():
            self.run_pipeline()
            self.assertEqual(owner_runs_left(self.organization), 1)
            self.owner_run()
        self.assertEqual(owner_runs_left(self.organization), 0)


@override_settings(MARKET_DATA=INLINE)
class OwnerPageTests(OwnerReviewTests):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)

    def buy(self):
        ToolSelection.objects.create(organization=self.organization, tool_key="competitive", status=ToolSelection.Status.SELECTED)

    def test_start_needs_the_tool_then_shows_the_review_list(self):
        self.client.post("/app/competitive-analysis/start/")
        self.assertFalse(AcquisitionRun.objects.exists())
        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
        response = self.client.get("/app/competitive-analysis/")
        self.assertContains(response, "Check your competitors")
        self.assertContains(response, "Rival Grill")
        self.assertEqual(self.client.get("/app/competitive-analysis/status/").json()["phase"], "review")

    def test_add_accepts_only_places_the_owner_was_shown(self):
        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
        self.client.post("/app/competitive-analysis/add/", {"place_id": "place-never-shown-1"})
        self.assertFalse(Venue.objects.filter(google_place_id="place-never-shown-1").exists())
        session = self.client.session
        session["places_suggestions"] = {"place-shown-12345": {"name": "Shown Bistro", "address": "3 Pine St"}}
        session.save()
        self.client.post("/app/competitive-analysis/add/", {"place_id": "place-shown-12345"})
        run = AcquisitionRun.objects.get()
        self.assertIn("Shown Bistro", [venue.name for venue, _ in review_candidates(run)])

    def test_confirm_builds_the_report(self):
        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
            run = AcquisitionRun.objects.get()
            keep = [venue.pk for venue, _ in review_candidates(run)]
            self.client.post("/app/competitive-analysis/confirm/", {"keep": keep})
            dispatch.drain_inline()
        run.refresh_from_db()
        self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE)
        self.assertNotContains(self.client.get("/app/competitive-analysis/"), "Check your competitors")

    def test_confirm_ignores_bad_ids_and_runs_only_once(self):
        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
            run = AcquisitionRun.objects.get()
            first = review_candidates(run)[0][0]
            response = self.client.post("/app/competitive-analysis/confirm/", {"keep": ["abc", "", str(first.pk), "999999"]})
            self.assertEqual(response.status_code, 302)
            run.refresh_from_db()
            self.assertIsNotNone(run.confirmed_at)
            lanes = run.tasks.count()
            # A second confirm after review is over is refused and adds nothing.
            self.assertEqual(self.client.post("/app/competitive-analysis/confirm/", {"keep": [str(first.pk)]}).status_code, 404)
            self.assertEqual(run.tasks.count(), lanes)
        self.assertTrue(CompetitorChoice.objects.filter(restaurant=self.restaurant, choice=CompetitorChoice.Choice.EXCLUDE).exists())
        self.assertFalse(CompetitorChoice.objects.filter(restaurant=self.restaurant, venue=first).exists())

    def test_add_and_confirm_need_a_run_in_review(self):
        self.assertEqual(self.client.post("/app/competitive-analysis/add/", {"place_id": "place-shown-12345"}).status_code, 404)
        self.assertEqual(self.client.post("/app/competitive-analysis/confirm/", {"keep": ["1"]}).status_code, 404)
        self.assertEqual(self.client.get("/app/competitive-analysis/status/").json()["phase"], "done")

    def test_overview_says_in_progress_while_the_owner_run_is_open(self):
        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
        overview = self.client.get("/app/")
        self.assertContains(overview, "In progress")
        self.assertContains(overview, "Watch progress")

    def test_signed_out_visitors_are_sent_to_login(self):
        self.client.logout()
        for url in ("/app/competitive-analysis/", "/app/competitive-analysis/status/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn("login", response["Location"])
        self.assertEqual(self.client.post("/app/competitive-analysis/start/").status_code, 302)
        self.assertFalse(AcquisitionRun.objects.exists())

    def test_buying_at_onboarding_lands_on_the_page_with_the_run_started(self):
        with self.patches():
            response = self.client.post("/app/onboarding/tools/", {"tools": ["competitive"]})
        self.assertRedirects(response, "/app/competitive-analysis/", fetch_redirect_response=False)
        self.assertTrue(AcquisitionRun.objects.get().owner_review)

    def test_review_page_snapshot(self):
        import os
        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
        out = os.environ.get("SNAPSHOT_DIR")
        if out:
            open(os.path.join(out, "review.html"), "w").write(self.client.get("/app/competitive-analysis/").content.decode())

    def test_other_organizations_cannot_touch_the_run(self):
        from apps.workspace.tests import make_owner

        self.buy()
        with self.patches():
            self.client.post("/app/competitive-analysis/start/")
            dispatch.drain_inline()
        stranger, _ = make_owner("stranger@example.com", "Other Place")
        self.client.force_login(stranger)
        response = self.client.post("/app/competitive-analysis/confirm/", {"keep": [1]})
        self.assertEqual(response.status_code, 404)
        self.assertTrue(AcquisitionRun.objects.get().awaiting_review)


@override_settings(MARKET_DATA=INLINE)
class LocalResearchTests(PipelineTestCase):
    def test_onboarding_research_runs_once_and_never_becomes_the_report(self):
        with self.patches():
            run = start_region_research(self.restaurant)
            dispatch.drain_inline()
            run.refresh_from_db()
            self.assertEqual(run.kind, AcquisitionRun.Kind.REGION)
            self.assertEqual(list(run.tasks.values_list("kind", flat=True)), ["region_profile"])
            self.assertEqual(run.status, AcquisitionRun.Status.COMPLETE)
            self.assertEqual(FakeRegionalGateway.submits, 1)
            self.assertIsNone(start_region_research(self.restaurant))  # the profile is fresh: nothing to do
        self.assertIsNone(latest_run(self.restaurant))


@override_settings(MARKET_DATA={**INLINE, "FREE_CRAWL": True})
class MenuPrepTests(PipelineTestCase):
    """Signup prep: free website fetch plus one menu extraction. Never Firecrawl, never competitors."""

    def free_pages(self):
        text = "Starters\n" + "\n".join(f"Dish {n} with house sauce  ${10 + n}" for n in range(12))
        return {"accepted": True, "reason": "", "fetched": 1, "pages": [{"markdown": text, "metadata": {"sourceURL": "https://sample.example/menu", "title": "Menu"}}]}

    def test_prep_reads_the_menu_without_firecrawl(self):
        from apps.market_data.models import ExtractedMenu
        from apps.market_data.services import runner

        with self.patches(), patch("apps.market_data.services.crawl.freecrawl.crawl", return_value=self.free_pages()):
            run = runner.start_menu_prep(self.restaurant)
            dispatch.drain_inline()
        run.refresh_from_db()
        self.assertEqual(run.kind, AcquisitionRun.Kind.PREP)
        self.assertEqual(FakeFirecrawl.started, [])
        self.assertEqual(sorted(run.tasks.values_list("kind", flat=True)), ["crawl", "menu"])
        self.assertTrue(ExtractedMenu.objects.filter(venue=run.subject).exists())
        self.assertIsNone(latest_run(self.restaurant))  # never becomes the competitive report

    def test_prep_skips_when_free_fetch_is_not_enough(self):
        from apps.market_data.services import runner

        nothing = {"accepted": False, "reason": "needs JS", "fetched": 1, "pages": []}
        with self.patches(), patch("apps.market_data.services.crawl.freecrawl.crawl", return_value=nothing):
            run = runner.start_menu_prep(self.restaurant)
            dispatch.drain_inline()
        self.assertEqual(FakeFirecrawl.started, [])
        self.assertEqual(run.tasks.get().status, "skipped")

    def test_prep_is_not_started_twice_or_when_a_menu_exists(self):
        from apps.market_data.services import runner

        with self.patches(), patch("apps.market_data.services.crawl.freecrawl.crawl", return_value=self.free_pages()):
            self.assertIsNotNone(runner.start_menu_prep(self.restaurant))
            self.assertIsNone(runner.start_menu_prep(self.restaurant))  # a menu exists now (and a recent prep)
