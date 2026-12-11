from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from apps.specials import prompts
from apps.specials.models import SavedSpecial, SpecialRequest
from apps.specials.services import SpecialsRefused, create_request, generate_specials, preview, rank
from apps.workspace.tests import make_owner

CANDIDATES = {"candidates": [
    {"name": "Halibut cheeks & leek cream", "description": "Seared cheeks over leek cream.", "price": 24, "uses": ["halibut cheeks", "leeks"], "extras": [],
     "margin_rationale": "Cheap leeks carry it.", "kitchen_note": "One pan.", "fit": "Pacific Northwest.", "tags": ["Seafood", "comfort", "seafood"], "image_prompt": "Photo of seared halibut cheeks"},
    {"name": "Soft tomato bisque", "description": "Roasted tomato soup.", "price": None, "uses": ["tomatoes"], "extras": ["basil"],
     "margin_rationale": "Moves soft tomatoes.", "kitchen_note": "Batch.", "fit": "Fits.", "tags": ["soup"], "image_prompt": "Photo of tomato bisque"},
    {"name": "Bad price", "description": "x", "price": 9999, "uses": [], "extras": [], "margin_rationale": "y", "kitchen_note": "", "fit": "", "tags": []},
]}


def scores(name, margin=3, uses=3, ease=3, fit=3, local=3, sell=3):
    return {"name": name, "margin": margin, "uses_stock": uses, "kitchen_ease": ease, "concept_fit": fit, "local_trend_fit": local, "sellability": sell}


JUDGED = {"scores": [scores("Halibut cheeks & leek cream", 3, 3), scores("Soft tomato bisque", 5, 5, 5, 4, 3, 3), scores("Bad price", 1, 1, 1, 1, 1, 1)],
          "verdict": "The bisque moves the most stock.", "watch_out": "Taste the tomatoes first.", "runner_up_note": "Halibut if a seafood crowd."}


def fake_gateway(candidates=CANDIDATES, judged=JUDGED):
    gateway = MagicMock()
    gateway.generate.side_effect = [
        {"request_id": "req-1", "structured_output": candidates, "text": ""},
        {"request_id": "req-2", "structured_output": judged, "text": ""},
    ]
    gateway.generate_image.return_value = {"request_id": "img-1", "bytes": b"\xff\xd8jpegbytes", "content_type": "image/jpeg"}
    return gateway


@override_settings(SPECIALS={"MAX_PER_WEEK": 20, "DISPATCH": "inline"})
class SpecialsServiceTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("s@example.com", "Casa Uno")

    def test_two_calls_and_code_picks_the_winner(self):
        gateway = fake_gateway()
        record, reused = generate_specials(self.restaurant, "halibut cheeks, leeks, tomatoes", user=self.user, gateway=gateway)
        self.assertFalse(reused)
        self.assertEqual(gateway.generate.call_count, 2)
        self.assertEqual(record.status, "complete")
        self.assertEqual(record.ai_calls, 2)
        self.assertEqual([i["name"] for i in record.ideas][0], "Soft tomato bisque")  # the judge's scores, weighted in code
        self.assertTrue(record.ideas[0]["recommended"])
        self.assertFalse(record.ideas[1]["recommended"])
        self.assertEqual(record.ideas[-1]["name"], "Bad price")
        self.assertEqual(record.judge["watch_out"], "Taste the tomatoes first.")

    def test_candidates_are_cleaned(self):
        record, _ = generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway())
        by = {i["name"]: i for i in record.ideas}
        self.assertEqual(by["Halibut cheeks & leek cream"]["price"], "24.00")
        self.assertEqual(by["Halibut cheeks & leek cream"]["tags"], ["seafood", "comfort"])
        self.assertEqual(by["Bad price"]["price"], "")

    def test_code_total_not_model_total(self):
        ranked = rank([{"name": "A"}, {"name": "B"}], {"scores": [scores("A", 5, 5, 5, 5, 5, 5), scores("B", 1, 1, 1, 1, 1, 1)]})
        self.assertEqual((ranked[0]["name"], ranked[0]["total"]), ("A", 100))
        self.assertEqual(ranked[1]["total"], 20)

    def test_a_dish_already_on_the_menu_is_dropped(self):
        menu = {"source": "owner", "items": [{"name": "Soft Tomato Bisque", "price": None, "category": "", "description": ""}], "updated": None}
        with patch("apps.specials.services.restaurant_menu", return_value=menu):
            record, _ = generate_specials(self.restaurant, "tomatoes", gateway=fake_gateway())
        self.assertNotIn("Soft tomato bisque", [i["name"] for i in record.ideas])

    def test_judge_failure_still_shows_the_chefs_first_pick(self):
        gateway = MagicMock()
        gateway.generate.side_effect = [{"request_id": "r", "structured_output": CANDIDATES, "text": ""}, RuntimeError("boom")]
        record, _ = generate_specials(self.restaurant, "halibut cheeks", gateway=gateway)
        self.assertEqual(record.status, "complete")
        self.assertEqual(record.ideas[0]["name"], "Halibut cheeks & leek cream")
        self.assertIn("Judge pass failed", record.error)

    def test_asking_again_never_repeats_a_shown_or_saved_special(self):
        first, _ = generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway())
        shown = first.ideas[0]["name"]  # recommended but not saved
        gateway = fake_gateway()
        second, reused = generate_specials(self.restaurant, "halibut cheeks", gateway=gateway)
        self.assertFalse(reused)
        self.assertIn(shown, gateway.generate.call_args_list[0].args[0])  # sent to the model as already suggested
        self.assertNotIn(shown, [i["name"] for i in second.ideas])
        SavedSpecial.objects.create(restaurant=self.restaurant, name=second.ideas[0]["name"])
        third, _ = generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway())
        names = [i["name"] for i in third.ideas]
        self.assertNotIn(shown, names)
        self.assertNotIn(second.ideas[0]["name"], names)

    def test_all_repeats_fails_without_showing_a_duplicate(self):
        generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway())
        only = {"candidates": [CANDIDATES["candidates"][1]]}
        names = {i["name"] for r in SpecialRequest.objects.all() for i in r.ideas[:1]}
        only["candidates"][0] = dict(only["candidates"][0], name=sorted(names)[0])
        record, _ = generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway(only))
        self.assertEqual(record.status, "failed")

    def test_thumbs_and_saved_specials_reach_the_prompt(self):
        from apps.workspace.models import Feedback

        Feedback.objects.create(organization=self.restaurant.organization, tool_key="specials", area="special idea", subject="Old dish", verdict="down", note="too heavy")
        SavedSpecial.objects.create(restaurant=self.restaurant, name="Crab melt", tags=["seafood"])
        gateway = fake_gateway()
        generate_specials(self.restaurant, "halibut cheeks", gateway=gateway)
        text = gateway.generate.call_args_list[0].args[0]
        self.assertIn("OWNER FEEDBACK", text)
        self.assertIn("Crab melt", text)
        self.assertIn("halibut cheeks", text)

    def test_trends_reach_the_prompt(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.market_data.models import FoodTrendProfile

        FoodTrendProfile.objects.create(scope="national", period="2026-12", prompt_version=1, summary="s", expires_at=timezone.now() + timedelta(days=10),
                                        findings=[{"label": "Hot honey", "kind": "flavor", "detail": "Everywhere.", "momentum": "rising", "basis": "sourced"}])
        gateway = fake_gateway()
        record, _ = generate_specials(self.restaurant, "chicken", gateway=gateway)
        self.assertIn("Hot honey", gateway.generate.call_args_list[0].args[0])
        self.assertEqual(record.trend_period, "2026-12")

    @override_settings(SPECIALS={"MAX_PER_WEEK": 1, "MAX_OUTPUT_TOKENS": 500, "DISPATCH": "inline"})
    def test_weekly_cap_blocks_before_calling(self):
        gateway = fake_gateway()
        generate_specials(self.restaurant, "halibut cheeks", gateway=gateway)
        with self.assertRaises(SpecialsRefused):
            create_request(self.restaurant, "different thing")
        self.assertEqual(gateway.generate.call_count, 2)

    def test_rejects_empty_and_oversized_input(self):
        record, _ = create_request(self.restaurant, " ")  # ingredients are optional: everything on the menu is assumed on hand
        self.assertEqual(record.ingredients, "")
        record.delete()
        with self.assertRaises(SpecialsRefused):
            create_request(self.restaurant, "x" * 2000)
        self.assertEqual(SpecialRequest.objects.count(), 0)

    def test_unusable_response_fails_the_request(self):
        record, _ = generate_specials(self.restaurant, "halibut cheeks", gateway=fake_gateway({"candidates": []}))
        self.assertEqual(record.status, "failed")
        self.assertEqual(record.ideas, [])

    def test_preview_makes_no_call(self):
        info = preview(self.restaurant, "halibut cheeks")
        self.assertEqual(info["ai_calls"], 2)
        self.assertFalse(info["cached"])
        self.assertEqual(SpecialRequest.objects.count(), 0)

    def test_blank_ingredients_assume_the_menu_is_on_hand(self):
        gateway = fake_gateway()
        generate_specials(self.restaurant, "", gateway=gateway)
        self.assertIn("assume everything on the current menu", gateway.generate.call_args_list[0].args[0])

    def test_one_photo_is_made_from_the_winners_prompt(self):
        cands = {"candidates": [dict(CANDIDATES["candidates"][1], image_prompt="Overhead photo of a red tomato bisque in a white bowl")]
                 + [dict(CANDIDATES["candidates"][0], image_prompt="loser")]}
        gateway = fake_gateway(cands)
        record, _ = generate_specials(self.restaurant, "tomatoes", gateway=gateway)
        record.refresh_from_db()
        self.assertEqual(record.image_status, "ready")
        self.assertEqual(bytes(record.image)[:2], b"\xff\xd8")
        gateway.generate_image.assert_called_once()
        self.assertIn("tomato bisque", gateway.generate_image.call_args.args[0])

    @override_settings(SPECIALS={"MAX_PER_WEEK": 20, "DISPATCH": "inline", "IMAGES": False})
    def test_images_can_be_turned_off(self):
        gateway = fake_gateway()
        record, _ = generate_specials(self.restaurant, "tomatoes", gateway=gateway)
        gateway.generate_image.assert_not_called()
        self.assertEqual(record.image_status, "")

    def test_a_failed_photo_leaves_the_special(self):
        gateway = fake_gateway()
        gateway.generate_image.side_effect = RuntimeError("no")
        record, _ = generate_specials(self.restaurant, "tomatoes", gateway=gateway)
        record.refresh_from_db()
        self.assertEqual((record.status, record.image_status), ("complete", "failed"))

    def test_prompt_weights_cover_every_point(self):
        self.assertEqual(set(prompts.WEIGHTS), set(prompts.POINTS))


class SpecialsViewTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("v@example.com", "Casa Uno")

    def _run(self, text="halibut cheeks, leeks"):
        with override_settings(SPECIALS={"MAX_PER_WEEK": 20, "DISPATCH": "inline"}), patch("apps.specials.services.AIGateway", return_value=fake_gateway()):
            return self.client.post("/app/specials/generate/", {"ingredients": text})

    def test_requires_login(self):
        self.assertEqual(self.client.get("/app/specials/").status_code, 302)
        self.assertEqual(self.client.get("/app/specials/saved/").status_code, 302)

    def test_page_renders_for_owner(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get("/app/specials/"), "Your best special for tonight")

    def test_post_runs_and_shows_the_recommendation(self):
        self.client.force_login(self.user)
        self.assertRedirects(self._run(), "/app/specials/", fetch_redirect_response=False)
        page = self.client.get("/app/specials/")
        self.assertContains(page, "Soft tomato bisque")
        self.assertNotContains(page, "Taste the tomatoes first.")  # only the menu-style card is shown
        self.assertNotContains(page, "Also considered")
        self.assertContains(page, "/image.jpg")

    def test_pending_request_shows_working_state_and_blocks_a_second(self):
        self.client.force_login(self.user)
        SpecialRequest.objects.create(restaurant=self.restaurant, ingredients="x", input_hash="h", status="running")
        page = self.client.get("/app/specials/")
        self.assertContains(page, "Finding your best special")
        self.assertContains(page, 'http-equiv="refresh"')
        self.client.post("/app/specials/generate/", {"ingredients": "other stuff"})
        self.assertEqual(SpecialRequest.objects.count(), 1)

    def test_save_tag_search_and_delete(self):
        self.client.force_login(self.user)
        self._run()
        record = SpecialRequest.objects.get()
        self.client.post(f"/app/specials/save/{record.pk}/0/")
        self.client.post(f"/app/specials/save/{record.pk}/0/")  # no duplicate
        saved = SavedSpecial.objects.get()
        self.assertEqual(saved.name, "Soft tomato bisque")
        self.client.post(f"/app/specials/saved/{saved.pk}/edit/", {"action": "add_tags", "tags": "Soup, winter, SOUP"})
        saved.refresh_from_db()
        self.assertEqual(saved.tags, ["soup", "winter"])
        self.assertContains(self.client.get("/app/specials/saved/?tag=winter"), "Soft tomato bisque")
        self.assertNotContains(self.client.get("/app/specials/saved/?tag=dessert"), "Soft tomato bisque")
        self.assertContains(self.client.get("/app/specials/saved/?q=bisque"), "Soft tomato bisque")
        self.client.post(f"/app/specials/saved/{saved.pk}/edit/", {"action": "remove_tag", "tag": "winter"})
        saved.refresh_from_db()
        self.assertEqual(saved.tags, ["soup"])
        self.client.post(f"/app/specials/saved/{saved.pk}/edit/", {"action": "delete"})
        self.assertEqual(SavedSpecial.objects.count(), 0)

    def test_image_is_served_to_the_owner_only_and_dismiss_hides_but_keeps_the_name(self):
        self.client.force_login(self.user)
        self._run()
        record = SpecialRequest.objects.get()
        photo = self.client.get(f"/app/specials/{record.pk}/image.jpg")
        self.assertEqual((photo.status_code, photo["Content-Type"]), (200, "image/jpeg"))
        self.assertEqual(self.client.get(f"/app/specials/{record.pk}/image-status/").json(), {"status": "ready"})
        name = record.ideas[0]["name"]
        self.client.post(f"/app/specials/{record.pk}/dismiss/")
        self.assertNotContains(self.client.get("/app/specials/"), "Previous specials")
        from apps.specials.services import previous_names
        self.assertIn(name.lower(), previous_names(self.restaurant))  # still never offered again
        self.client.logout()
        other_user, _ = make_owner("p@example.com", "Other")
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(f"/app/specials/{record.pk}/image.jpg").status_code, 404)
        self.assertEqual(self.client.post(f"/app/specials/{record.pk}/dismiss/").status_code, 404)

    def test_previous_specials_grid_marks_saved(self):
        self.client.force_login(self.user)
        for n, name in enumerate(["Old Chowder", "Newer Soup"]):
            SpecialRequest.objects.create(restaurant=self.restaurant, ingredients="", input_hash=f"o{n}", status="complete",
                                          ideas=[{"name": name, "description": "d", "price": "9.00", "uses": [], "tags": []}])
        SavedSpecial.objects.create(restaurant=self.restaurant, name="Old Chowder")
        page = self.client.get("/app/specials/")
        self.assertContains(page, "Previous specials")
        self.assertContains(page, "Old Chowder")
        self.assertContains(page, "is-saved")

    def test_other_orgs_specials_are_not_reachable(self):
        other_user, other = make_owner("o@example.com", "Other")
        rec = SpecialRequest.objects.create(restaurant=other, ingredients="secret", input_hash="h", status="complete",
                                            ideas=[{"name": "Secret dish", "description": "", "price": "", "why": "", "uses": [], "tags": []}])
        theirs = SavedSpecial.objects.create(restaurant=other, name="Secret saved")
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get("/app/specials/"), "Secret dish")
        self.assertNotContains(self.client.get("/app/specials/saved/"), "Secret saved")
        self.assertEqual(self.client.post(f"/app/specials/save/{rec.pk}/0/").status_code, 404)
        self.client.post(f"/app/specials/saved/{theirs.pk}/edit/", {"action": "delete"})
        self.assertTrue(SavedSpecial.objects.filter(pk=theirs.pk).exists())
