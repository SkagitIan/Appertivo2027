import io
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.market_data.models import ExtractedMenu, MenuItem, Venue, VenueReview
from apps.market_synthesis.models import SynthesisRun
from apps.market_synthesis.services import dispatch, runner
from apps.market_synthesis.services.pack import build_pack, venue_label
from apps.market_synthesis.services.validate import validate_findings
from apps.menu_analysis.models import Ingredient


def venue(place, rows=(), reviews=()):
    v = Venue.objects.create(google_place_id=place, name=place.upper(), places_normalized={"rating": 4.5, "user_rating_count": 100, "price_level": "PRICE_LEVEL_MODERATE"})
    if rows:
        menu = ExtractedMenu.objects.create(venue=v, input_hash=place, status="complete")
        for section, name, desc, price in rows:
            MenuItem.objects.create(menu=menu, name=name, category=section, description=desc, price_min=price)
    for i, text in enumerate(reviews):
        VenueReview.objects.create(venue=v, provider="outscraper", external_id=f"{place}{i}", rating=4, text=text)
    return v


class World(TestCase):
    def setUp(self):
        Ingredient.objects.create(name="beef", category="protein")
        self.subject = venue("subj", [("Entrees", "Ribeye", "beef", Decimal("40")), ("Cocktails", "Old Fashioned", "bourbon", Decimal("12"))], ["Great steak", ""])
        self.rival = venue("riv", [("Entrees", "Burger", "beef patty", None)], ["Loved the burger and the 3 sauces"])
        self.nomenu = venue("none")


class PackTests(World):
    def test_pack_has_every_section_ids_includes_drinks_and_leaves_empty_reviews_out(self):
        pack = build_pack(self.subject, [self.rival, self.nomenu])
        text = pack["text"]
        for section in ("1 VENUES", "2 MENUS", "3 REVIEWS", "4 REGIONAL PROFILE", "5 NUMBERS", "6 DISH MENTIONS", "7 VENUES NAMED BY GUESTS", "8 REVIEW TIMELINE", "9 WHAT THE REVIEW ANALYSIS READ", "10 DATA LIMITS"):
            self.assertIn(section, text)
        self.assertIn("Ribeye", text)
        self.assertIn("[drink] Old Fashioned | 12.00", text)  # drinks are in, marked, one short line
        self.assertNotIn("Cocktails", text)  # no section column on drink rows
        self.assertNotIn(f"| {venue_label(self.subject)} |", text.split("=== 3 REVIEWS")[0].split("=== 2 MENUS")[1])  # rows sit under a venue header
        self.assertIn("NO MENU FOUND", text)
        self.assertIn("blank = none published", text)  # the header says what a blank price means
        self.assertRegex(text, r"I\d+ \| Entrees \| Burger \|  \|")  # blank, not zero
        self.assertIn("Great steak", text)
        self.assertEqual(sum(1 for k in pack["index"] if k.startswith("R")), 2)  # the empty-text review is not in the pack
        self.assertTrue(pack["hash"])

    def test_pack_is_deterministic(self):
        self.assertEqual(build_pack(self.subject, [self.rival])["hash"], build_pack(self.subject, [self.rival])["hash"])


class ValidateTests(World):
    def setUp(self):
        super().setUp()
        self.pack = build_pack(self.subject, [self.rival])
        self.review = next(k for k, v in self.pack["index"].items() if k.startswith("R") and v["venue"] == self.rival.pk)
        self.item = next(k for k, v in self.pack["index"].items() if k.startswith("I") and v["venue"] == self.subject.pk)

    def finding(self, **kw):
        base = {"title": "T", "what_the_data_shows": "A guest in one cited review mentions the burger.", "evidence_ids": [self.review, self.item], "numbers_used": [],
                "why_it_matters": "x", "suggested_test": "y", "confidence_level": "low", "confidence_reason": "one review"}
        return {**base, **kw}

    def check(self, **kw):
        return validate_findings({"findings": [self.finding(**kw)]}, self.pack)

    def test_valid_finding_is_kept(self):
        kept, dropped = self.check()
        self.assertEqual((len(kept), len(dropped)), (1, 0))

    def test_unknown_ids_are_removed_and_a_finding_with_none_left_is_dropped(self):
        kept, _ = self.check(evidence_ids=[self.review, self.item, "R999999"])
        self.assertEqual(kept[0]["evidence_ids"], [self.review, self.item])
        kept, dropped = self.check(evidence_ids=["R999999"])
        self.assertEqual((kept, len(dropped)), ([], 1))

    def test_invented_number_is_dropped_but_counts_and_cited_values_are_allowed(self):
        _, dropped = self.check(what_the_data_shows="Prices run 47% higher.")
        self.assertIn("not in the pack", dropped[0]["reason"])
        kept, _ = self.check(what_the_data_shows="1 cited review gives 4 stars.")
        self.assertEqual(len(kept), 1)

    def test_numbers_used_must_come_from_the_pack(self):
        kept, dropped = self.check(numbers_used=[{"label": "made up", "value": "73"}])
        self.assertEqual(kept, [])
        self.assertIn("numbers_used", dropped[0]["reason"])

    def test_revenue_claim_is_dropped(self):
        _, dropped = self.check(why_it_matters="This will lift revenue.")
        self.assertIn("revenue", dropped[0]["reason"])


OUTPUT = {"findings": [], "numbers_needed": ["share of reviews mentioning wait"], "data_gaps": ["no menu for NONE"]}


class RunnerTests(World):
    def run_it(self, caller, **settings_kw):
        run = runner.create_run(self.subject, [self.rival])
        return runner.run_synthesis(run, caller=caller)

    def test_plan_makes_no_call_and_reports_sizes_and_cap(self):
        with mock.patch("apps.market_synthesis.services.runner.AIGateway") as gw:
            info = runner.plan(self.subject, [self.rival])
        gw.assert_not_called()
        self.assertEqual(info["planned_ai_calls"], 1)
        self.assertIn("3 reviews", info["sections"])
        self.assertTrue(info["within_cap"])

    def test_one_call_is_made_and_saved(self):
        caller = mock.Mock(return_value=(OUTPUT, {"input_tokens": 10}))
        run = self.run_it(caller)
        self.assertEqual(caller.call_count, 1)
        self.assertEqual((run.status, run.ai_calls, run.numbers_needed, run.data_gaps), ("complete", 1, OUTPUT["numbers_needed"], OUTPUT["data_gaps"]))
        self.assertIn("Ribeye", run.pack_text)

    def test_identical_pack_is_never_sent_twice(self):
        self.run_it(mock.Mock(return_value=(OUTPUT, {})))
        second = mock.Mock()
        run = self.run_it(second)
        second.assert_not_called()
        self.assertEqual((run.ai_calls, run.status), (0, "complete"))
        self.assertIsNotNone(run.cached_from)
        self.assertFalse(runner.plan(self.subject, [self.rival])["planned_ai_calls"])

    @override_settings(MARKET_SYNTHESIS={**__import__("django.conf").conf.settings.MARKET_SYNTHESIS, "MAX_INPUT_TOKENS": 10})
    def test_pack_over_the_cap_blocks_the_call(self):
        caller = mock.Mock()
        with self.assertRaises(runner.SynthesisBlocked):
            self.run_it(caller)
        caller.assert_not_called()

    @override_settings(MARKET_SYNTHESIS={**__import__("django.conf").conf.settings.MARKET_SYNTHESIS, "DISPATCH": "inline"})
    def test_failure_is_recorded_on_the_run(self):
        run = runner.create_run(self.subject, [self.rival])
        with mock.patch("apps.market_synthesis.services.runner._gateway_call", side_effect=RuntimeError("boom")):
            dispatch.start(run)
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")
        self.assertIn("boom", run.notes[0])


class CommandTests(World):
    def test_default_is_a_dry_run(self):
        out = io.StringIO()
        with mock.patch("apps.market_synthesis.services.runner.AIGateway") as gw:
            call_command("synthesize_market", "--venue", "subj", "--competitor", "riv", stdout=out)
        gw.assert_not_called()
        self.assertIn("planned AI calls: 1", out.getvalue())
        self.assertEqual(SynthesisRun.objects.count(), 0)


class CategoryTests(World):
    def setUp(self):
        super().setUp()
        self.pack = build_pack(self.subject, [self.rival])
        self.rid = next(k for k, v in self.pack["index"].items() if k.startswith("R") and v["venue"] == self.subject.pk)

    def out(self, **cat):
        base = {"category": "Service", "verdict": "mixed", "summary": "Mixed.", "good": [{"point": "Friendly staff.", "evidence_ids": [self.rid]}], "bad": [], "versus_competitors": [], "evidence_is_thin": True}
        return {"category_reports": [{**base, **cat}]}

    def test_valid_points_are_kept_and_bad_ones_dropped_with_reason(self):
        from apps.market_synthesis.services.validate import validate_categories
        cats, dropped = validate_categories(self.out(bad=[{"point": "Waits of 90 minutes.", "evidence_ids": [self.rid]}, {"point": "No cite.", "evidence_ids": ["R999999"]}]), self.pack)
        self.assertEqual([p["point"] for p in cats[0]["good"]], ["Friendly staff."])
        self.assertEqual(cats[0]["bad"], [])
        self.assertEqual(len(dropped), 2)  # the invented 90 and the unknown id
        self.assertIn("Service / bad", dropped[0]["reason"])

    def test_summary_with_unsupported_number_is_blanked(self):
        from apps.market_synthesis.services.validate import validate_categories
        cats, dropped = validate_categories(self.out(summary="Scores 87% overall."), self.pack)
        self.assertEqual(cats[0]["summary"], "")
        self.assertIn("summary", dropped[0]["reason"])

    def test_category_without_any_valid_point_is_not_shown_unless_not_enough_data(self):
        from apps.market_synthesis.services.validate import validate_categories
        self.assertEqual(validate_categories(self.out(good=[]), self.pack)[0], [])
        self.assertEqual(len(validate_categories(self.out(good=[], verdict="not_enough_data"), self.pack)[0]), 1)

    def test_runner_saves_categories(self):
        run = runner.create_run(self.subject, [self.rival])
        runner.run_synthesis(run, caller=lambda prompt, r: (self.out() | {"findings": [], "numbers_needed": [], "data_gaps": []}, {}))
        self.assertEqual(run.categories[0]["category"], "Service")


class RowNumberTests(World):
    def test_numbers_printed_on_cited_rows_are_allowed_and_digits_in_names_are_not_numbers(self):
        from apps.market_synthesis.services.pack import NUMBER, row_numbers
        pack = build_pack(self.subject, [self.rival])
        self.assertEqual(NUMBER.findall("13moons and 4.5 stars, 1,010 reviews, 14oz"), ["4.5", "1,010", "14"])
        self.assertIn(4.5, pack["index"][f"V{self.subject.pk}"]["numbers"])  # Google rating on the venue row
        item = next(k for k in pack["index"] if k.startswith("I"))
        self.assertTrue(pack["index"][item]["numbers"])
        self.assertIn(40.0, row_numbers("I1 | V1 | Entrees | Ribeye 14oz | 40.00 | beef"))
        kept, dropped = validate_findings({"findings": [{"title": "T", "what_the_data_shows": "The venue is rated 4.5 and the ribeye is 40.00.", "evidence_ids": [f"V{self.subject.pk}", item],
                                                          "numbers_used": [], "why_it_matters": "x", "suggested_test": "Track item sales.", "confidence_level": "low", "confidence_reason": "r"}]}, pack)
        self.assertEqual((len(kept), len(dropped)), (1, 0))  # "sales" in a suggested test is allowed

    def test_section_numbers_show_percentages_and_regional_rows_have_ids(self):
        pack = build_pack(self.subject, [self.rival])
        self.assertNotIn("_share=0.", pack["numbers_text"])
        self.assertIn("main-course items only", pack["numbers_text"])


class V3Tests(World):
    def setUp(self):
        super().setUp()
        self.pack = build_pack(self.subject, [self.rival])
        self.review = next(k for k, v in self.pack["index"].items() if k.startswith("R") and v["venue"] == self.rival.pk)
        self.item = next(k for k, v in self.pack["index"].items() if k.startswith("I") and v["venue"] == self.subject.pk)

    def finding(self, ids):
        return {"title": "T", "lens": "other", "what_the_data_shows": "One guest mentions the burger.", "evidence_ids": ids, "numbers_used": [], "why_it_matters": "x",
                "suggested_test": "y", "question_for_owner": "", "confidence_level": "low", "confidence_reason": "r"}

    def test_finding_needs_two_kinds_of_rows(self):
        kept, dropped = validate_findings({"findings": [self.finding([self.review])]}, self.pack)
        self.assertEqual((kept, len(dropped)), ([], 1))
        self.assertIn("only one kind", dropped[0]["reason"])
        kept, _ = validate_findings({"findings": [self.finding([self.review, self.item])]}, self.pack)
        self.assertEqual(len(kept), 1)

    def test_workings_keep_only_real_ids(self):
        from apps.market_synthesis.services.validate import validate_workings
        out = validate_workings({"workings": [{"join": "burger praise vs menu", "evidence_ids": [self.review, "R999999"]}, {"join": "nothing", "evidence_ids": ["R999999"]}]}, self.pack)
        self.assertEqual(out, [{"join": "burger praise vs menu", "evidence_ids": [self.review]}])

    def test_pack_has_hours_replies_dish_mentions_and_signal_rows(self):
        Venue.objects.filter(pk=self.subject.pk).update(name="Max Dale")
        menu = self.rival.menus.first() if hasattr(self.rival, "menus") else ExtractedMenu.objects.get(venue=self.rival)
        MenuItem.objects.create(menu=menu, name="Prime Rib Dip", category="Entrees", description="beef", price_min=Decimal("18"))
        VenueReview.objects.filter(venue=self.rival).update(owner_response="Thanks for visiting!", text="Loved the prime rib dip. Better than Max Dale, though the wait was long.")
        self.rival.places_normalized = {**self.rival.places_normalized, "regular_opening_hours": {"periods": [{"open": {"day": 5, "hour": 11, "minute": 0}, "close": {"day": 5, "hour": 21, "minute": 0}}]}}
        self.rival.save()
        self.subject.refresh_from_db()
        text = build_pack(self.subject, [self.rival])["text"]
        self.assertIn("Fri 11:00-21:00", text)
        self.assertIn("OWNER REPLY: Thanks for visiting!", text)
        self.assertIn("main-course price ladder", text)
        self.assertIn("waits or slow service", text)
        self.assertIn("Guests naming another venue", text)
        self.assertRegex(text, r"M1 \| V\d+ \| I\d+ Prime Rib Dip")
        self.assertRegex(text, r"X1 \| R\d+ \| V\d+ \| V\d+")  # the guest naming the subject venue


class RobustnessTests(World):
    def test_numbers_with_thousands_separators_do_not_crash_validation(self):
        pack = build_pack(self.subject, [self.rival])
        rid = next(k for k, v in pack["index"].items() if k.startswith("R"))
        item = next(k for k in pack["index"] if k.startswith("I"))
        f = {"title": "T", "lens": "other", "what_the_data_shows": "Of 1,010 Google reviews, one is cited.", "evidence_ids": [rid, item], "numbers_used": [{"label": "n", "value": "1,010"}],
             "why_it_matters": "x", "suggested_test": "y", "question_for_owner": "", "confidence_level": "low", "confidence_reason": "r"}
        kept, dropped = validate_findings({"findings": [f]}, pack)
        self.assertEqual(len(kept) + len(dropped), 1)  # judged, not crashed

    def test_paid_answer_is_saved_even_if_checking_fails(self):
        run = runner.create_run(self.subject, [self.rival])
        with mock.patch("apps.market_synthesis.services.runner._apply", side_effect=RuntimeError("checker bug")):
            with self.assertRaises(RuntimeError):
                runner.run_synthesis(run, caller=lambda prompt, r: ({"findings": [], "numbers_needed": [], "data_gaps": []}, {"input_tokens": 5}))
        run.refresh_from_db()
        self.assertEqual(run.raw_output["findings"], [])
        self.assertEqual(run.usage, {"input_tokens": 5})


class StricterCheckTests(World):
    def setUp(self):
        super().setUp()
        self.pack = build_pack(self.subject, [self.rival])
        self.review = next(k for k, v in self.pack["index"].items() if k.startswith("R") and v["venue"] == self.rival.pk)
        self.item = next(k for k, v in self.pack["index"].items() if k.startswith("I") and v["venue"] == self.subject.pk)
        self.number_row = next(k for k in self.pack["index"] if k.startswith("N"))

    def f(self, text, ids):
        return {"title": "T", "lens": "other", "what_the_data_shows": text, "evidence_ids": ids, "numbers_used": [], "why_it_matters": "x", "suggested_test": "y",
                "question_for_owner": "", "confidence_level": "low", "confidence_reason": "r"}

    def test_a_number_elsewhere_in_the_numbers_section_no_longer_counts_unless_cited(self):
        # a number printed only on an uncited N row must not support a claim
        other, stray = "N999", 777
        self.pack["index"][other] = dict(self.pack["index"][self.number_row], numbers={float(stray)})
        kept, dropped = validate_findings({"findings": [self.f(f"A figure of {stray} appears.", [self.review, self.item])]}, self.pack)
        self.assertEqual(kept, [])
        self.assertIn("not in the pack or the cited rows", dropped[0]["reason"])
        kept, _ = validate_findings({"findings": [self.f(f"A figure of {stray} appears.", [self.review, self.item, other])]}, self.pack)
        self.assertEqual(len(kept), 1)

    def test_ids_repeated_inside_text_are_removed(self):
        kept, _ = validate_findings({"findings": [self.f("One guest mentions the burger. [R12, I34]", [self.review, self.item])]}, self.pack)
        self.assertEqual(kept[0]["what_the_data_shows"], "One guest mentions the burger.")


class CompareModelTests(World):
    def test_other_model_is_not_served_from_the_first_models_result(self):
        out = {"findings": [], "workings": [], "category_reports": [], "numbers_needed": [], "data_gaps": []}
        first = runner.create_run(self.subject, [self.rival], provider="openai", model="m1")
        runner.run_synthesis(first, caller=lambda prompt, r: (out, {}))
        second = runner.create_run(self.subject, [self.rival], provider="gemini", model="g1")
        calls = []
        runner.run_synthesis(second, caller=lambda prompt, r: (calls.append(r.provider) or out, {}))
        self.assertEqual(calls, ["gemini"])
        self.assertIsNone(second.cached_from)
        same = runner.create_run(self.subject, [self.rival], provider="gemini", model="g1")
        runner.run_synthesis(same, caller=lambda prompt, r: self.fail("identical pack on the same model must not be re-sent"))
        self.assertEqual(same.cached_from, second)

    def test_gateway_gets_the_runs_provider_and_model(self):
        run = runner.create_run(self.subject, [self.rival], provider="gemini", model="g1")
        with mock.patch("apps.market_synthesis.services.runner.AIGateway") as gw:
            gw.return_value.generate.return_value = {"structured_output": {"findings": []}, "usage": {}}
            runner._gateway_call("pack", run)
        kwargs = gw.return_value.generate.call_args.kwargs
        self.assertEqual((kwargs["provider"], kwargs["model"]), ("gemini", "g1"))

    def test_prompt_speaks_to_the_owner(self):
        from apps.market_synthesis.prompts import SYSTEM
        self.assertIn("I never saw that", SYSTEM)


class UnparsedAnswerTests(World):
    def test_invalid_json_keeps_the_text_and_says_why(self):
        run = runner.create_run(self.subject, [self.rival], provider="gemini", model="g1")
        with mock.patch("apps.market_synthesis.services.runner.AIGateway") as gw:
            gw.return_value.generate.return_value = {"structured_output": None, "text": '{"findings": [{"title": "cut', "provider": "gemini", "model": "g1",
                                                       "usage": {"output_tokens": 16000}, "metadata": {"finish_reason": "MAX_TOKENS"}}
            with self.assertRaises(runner.SynthesisBlocked) as ctx:
                runner._gateway_call("pack", run)
        self.assertIn("MAX_TOKENS", str(ctx.exception))
        run.refresh_from_db()
        self.assertEqual(run.raw_output["unparsed_text"], '{"findings": [{"title": "cut')


class OutputLimitTests(World):
    def test_comparison_provider_gets_the_larger_output_limit(self):
        main = runner.create_run(self.subject, [self.rival], provider="openai", model="m")
        other = runner.create_run(self.subject, [self.rival], provider="gemini", model="g")
        with self.settings(MARKET_SYNTHESIS={**settings.MARKET_SYNTHESIS, "PROVIDER": "openai", "MAX_OUTPUT_TOKENS": 16000, "COMPARE_MAX_OUTPUT_TOKENS": 48000}):
            self.assertEqual((runner.max_output_tokens(main), runner.max_output_tokens(other)), (16000, 48000))


class ConfidenceCapTests(World):
    def test_findings_resting_on_one_review_cannot_be_rated_high(self):
        pack = build_pack(self.subject, [self.rival])
        review = next(k for k in pack["index"] if k.startswith("R"))
        item = next(k for k in pack["index"] if k.startswith("I"))
        f = {"title": "T", "lens": "other", "what_the_data_shows": "One guest mentions it.", "evidence_ids": [review, item], "numbers_used": [], "why_it_matters": "x",
             "suggested_test": "y", "question_for_owner": "", "confidence_level": "high", "confidence_reason": "Strong."}
        kept, _ = validate_findings({"findings": [f]}, pack)
        self.assertEqual(kept[0]["confidence_level"], "low")
        self.assertTrue(kept[0]["confidence_capped"])
        numbers_only = {**f, "evidence_ids": [item, next(k for k in pack["index"] if k.startswith("N"))]}
        kept, _ = validate_findings({"findings": [numbers_only]}, pack)
        self.assertEqual(kept[0]["confidence_level"], "high")


class InsightTests(World):
    def make_signals(self):
        from datetime import datetime, timezone as tz

        from apps.review_analysis.models import ReviewAnalysisRun, ReviewSignal

        run = ReviewAnalysisRun.objects.create(subject=self.subject)
        for i, review in enumerate(VenueReview.objects.all().order_by("pk")):
            review.published_at = datetime(2026, 11 - i % 3, 5, tzinfo=tz.utc)
            review.save()
        rival_review = VenueReview.objects.get(venue=self.rival)
        for item in ({"topic": "dish", "target": "Burger", "normalized_target": "Burger", "sentiment": "positive", "stance": "praise"},
                     {"topic": "food_quality", "target": "", "sentiment": "positive", "stance": "praise"},
                     {"topic": "request", "target": "brunch", "sentiment": "neutral", "stance": "request"}):
            ReviewSignal.objects.create(run=run, review=rival_review, evidence="q", occasion="family", **{"normalized_target": "", **item})
        return rival_review

    def test_timeline_rows_exist_even_without_any_review_analysis(self):
        pack = build_pack(self.subject, [self.rival])
        self.assertIn("Review timeline", pack["text"])
        self.assertIn("no dated reviews stored", pack["text"])
        self.assertIn("Review analysis tables: none", pack["text"])

    def test_review_analysis_tables_are_added_when_the_analysis_exists(self):
        review = self.make_signals()
        pack = build_pack(self.subject, [self.rival])
        text = pack["text"]
        self.assertRegex(text, r"T1 \| V\d+ \| 1 \| 2026-")  # the subject holds one review with text, now dated
        self.assertIn("MARKET (all venues)", text)
        self.assertIn("topic mix", text)
        self.assertIn("food_quality 1", text)
        self.assertRegex(text, r"A\d+ \| V\d+ \| Burger \| 1 \| 0 \| yes \| R%d" % review.pk)
        self.assertIn("brunch", text)
        self.assertIn("family 1", text)
        self.assertTrue(any(k.startswith("A") for k in pack["index"]) and any(k.startswith("T") for k in pack["index"]))

    def test_findings_can_cite_the_new_rows(self):
        self.make_signals()
        pack = build_pack(self.subject, [self.rival])
        a_row = next(k for k in pack["index"] if k.startswith("A"))
        review = next(k for k, v in pack["index"].items() if k.startswith("R") and v["venue"] == self.rival.pk)
        f = {"title": "T", "lens": "other", "what_the_data_shows": "Guests ask for something.", "evidence_ids": [a_row, review], "numbers_used": [], "why_it_matters": "x",
             "suggested_test": "y", "question_for_owner": "", "confidence_level": "low", "confidence_reason": "r"}
        kept, dropped = validate_findings({"findings": [f]}, pack)
        self.assertEqual((len(kept), len(dropped)), (1, 0))


class OpenPromptTests(World):
    def test_open_run_uses_its_own_prompt_schema_and_cache_and_sorts_by_surprise(self):
        from apps.market_synthesis.prompts import OPEN_PROMPT_VERSION, OPEN_SCHEMA, PROMPT_VERSION

        pack = build_pack(self.subject, [self.rival])
        review = next(k for k, v in pack["index"].items() if k.startswith("R") and v["venue"] == self.rival.pk)
        item = next(k for k in pack["index"] if k.startswith("I"))

        def finding(title, score):
            return {"title": title, "what_the_data_shows": "Two guests mention it.", "evidence_ids": [review, item], "numbers_used": [], "why_it_matters": "x", "suggested_test": "y",
                    "question_for_owner": "", "confidence_level": "low", "confidence_reason": "r", "surprise_score": score, "owner_already_knows": "unlikely", "why_surprising": "w"}

        out = {"findings": [finding("meh", 2), finding("wow", 5)], "numbers_needed": [], "data_gaps": []}
        normal = runner.create_run(self.subject, [self.rival])
        runner.run_synthesis(normal, caller=lambda prompt, r: ({"findings": [], "workings": [], "category_reports": [], "numbers_needed": [], "data_gaps": []}, {}))
        run = runner.create_run(self.subject, [self.rival], open_prompt=True)
        self.assertEqual((normal.prompt_version, run.prompt_version), (PROMPT_VERSION, OPEN_PROMPT_VERSION))
        runner.run_synthesis(run, caller=lambda prompt, r: (out, {}))  # not served from the normal run's result
        self.assertEqual([f["title"] for f in run.findings], ["wow", "meh"])
        self.assertIsNone(run.cached_from)
        with mock.patch("apps.market_synthesis.services.runner.AIGateway") as gw:
            gw.return_value.generate.return_value = {"structured_output": out, "usage": {}}
            runner._gateway_call("pack", run)
        self.assertEqual(gw.return_value.generate.call_args.kwargs["response_schema"], OPEN_SCHEMA)


class CardHelperTests(TestCase):
    def test_shorten_cuts_at_a_sentence_and_mix_counts_row_kinds(self):
        from apps.market_synthesis.api import evidence_mix, headline_stat, shorten

        text = "First sentence is here. " + "Second sentence runs on and on " * 20
        self.assertEqual(shorten(text, 50), "First sentence is here.")
        self.assertTrue(shorten("word " * 100, 40).endswith("…"))
        self.assertEqual([(m["label"], m["count"]) for m in evidence_mix(["R1", "R2", "I3"])], [("reviews", 2), ("menu items", 1)])
        self.assertEqual(headline_stat([{"label": "x", "value": "no digits"}, {"label": "p", "value": "$36.50"}])["value"], "$36.50")
        self.assertIsNone(headline_stat([]))


class PeerTests(TestCase):
    def setUp(self):
        from apps.market_data.models import CompetitorEntry, CompetitorSet

        for name, category in (("beef", "protein"), ("salmon", "seafood"), ("pasta", "grain"), ("chicken", "protein")):
            Ingredient.objects.create(name=name, category=category)
        self.subject = venue("subj", [("Entrees", "Ribeye", "beef", Decimal("40")), ("Entrees", "Salmon plate", "salmon", Decimal("34"))])
        self.direct = venue("direct", [("Entrees", "Filet", "beef", Decimal("45"))])
        self.date_steak = venue("datesteak", [("Entrees", "Strip", "beef", Decimal("38")), ("Entrees", "Salmon", "salmon", Decimal("30"))])
        self.date_italian = venue("dateitalian", [("Entrees", "Spaghetti", "pasta", Decimal("20"))])
        self.casual = venue("casual", [("Entrees", "Fried chicken plate", "chicken", Decimal("15"))])
        self.owner_added = venue("owneradded")
        self.bolognese = venue("bolognese", [("Entrees", "Bolognese", "beef", Decimal("24")), ("Entrees", "Salmon", "salmon", Decimal("26"))])
        self.bolognese.primary_type = "italian_restaurant"
        self.bolognese.save()
        competitor_set = CompetitorSet.objects.create(subject=self.subject, status="resolved")
        for rank, (v, occasion) in enumerate([(self.direct, "direct"), (self.date_steak, "date_night"), (self.date_italian, "date_night"), (self.casual, "family_casual"), (self.bolognese, "date_night")], 1):
            CompetitorEntry.objects.create(competitor_set=competitor_set, rank=rank, ai_name=v.name, occasion=occasion, match_status="matched", venue=v)
        self.rivals = [self.direct, self.date_steak, self.date_italian, self.casual, self.owner_added, self.bolognese]
        from apps.menu_analysis.models import DishIngredient

        for item in MenuItem.objects.select_related("menu__venue"):  # what the menu matcher would have linked
            DishIngredient.objects.create(venue=item.menu.venue, venue_item=item, ingredient=Ingredient.objects.get(name=item.description), provenance="listed")

    def test_tiers_use_menu_overlap_cuisine_and_owner_additions(self):
        from apps.menu_analysis.services import peers

        tiers = peers.classify(self.subject, self.rivals)
        self.assertEqual({v.name: tiers[v.pk]["tier"] for v in self.rivals},
                         {"DIRECT": "peer", "DATESTEAK": "peer", "DATEITALIAN": "adjacent", "CASUAL": "adjacent", "OWNERADDED": "peer", "BOLOGNESE": "adjacent"})
        self.assertIn("italian cuisine", tiers[self.bolognese.pk]["why"])  # shares the meats and fish, but another cuisine
        self.assertIn("100%", tiers[self.date_steak.pk]["why"])
        self.assertIn("only 0%", tiers[self.date_italian.pk]["why"])
        self.assertEqual(peers.peers_of(self.subject, self.rivals, tiers), [self.direct, self.date_steak, self.owner_added])

    def test_pack_labels_roles_and_adds_peer_only_price_numbers(self):
        text = build_pack(self.subject, self.rivals)["text"]
        self.assertIn("adjacent = competes for the same guests another way", text)
        self.assertIn("adjacent | ", text)
        self.assertIn("LIKE-FOR-LIKE PEERS ONLY (3 peers)", text)

    def test_no_peer_only_rows_when_every_rival_is_a_peer(self):
        text = build_pack(self.subject, [self.direct, self.owner_added])["text"]
        self.assertNotIn("LIKE-FOR-LIKE PEERS ONLY", text)
