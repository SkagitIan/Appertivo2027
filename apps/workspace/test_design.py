from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse


class DesignSystemTests(TestCase):
    @override_settings(STAFF_ONLY_TOOLS=False)
    def test_gallery_is_always_private(self):
        url = reverse("design-system")
        self.assertEqual(url, "/design-system/")
        self.assertEqual(self.client.get(url).status_code, 404)
        user = get_user_model().objects.create_user(username="owner")
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 404)
        user.is_staff = True
        user.save()
        page = self.client.get(url)
        self.assertContains(page, "Juniper Kitchen")
        self.assertContains(page, "noindex,nofollow")
        self.assertIn("no-store", page["Cache-Control"])
        self.assertTemplateUsed(page, "components/comparison.html")
        self.assertTemplateUsed(page, "components/dish_sheets.html")
        self.assertNotContains(page, "data-watch-url")
        self.assertNotContains(page, "data-start-url")
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertNotContains(self.client.get("/sitemap.xml"), url)

    @override_settings(STAFF_ONLY_TOOLS=True)
    def test_reference_scope_and_redirect(self):
        from .tests import make_owner

        user, _ = make_owner("sample@example.com", "Example")
        self.client.force_login(user)
        self.assertRedirects(self.client.get("/app/"), "/app/price-check/")
        self.assertTemplateUsed(self.client.get("/app/price-check/"), "components/shell.html")
        self.assertContains(self.client.get("/app/settings/"), "site/css/tokens.css", count=1)
        user.is_staff = True
        user.save()
        self.assertTemplateUsed(self.client.get("/app/"), "components/shell.html")

    def test_gallery_and_owner_comparison_have_the_same_controls(self):
        from django.template.loader import render_to_string

        row = {"name": "Soup & salad", "category": "Lunch", "menu_order": 0, "sheet_index": 1, "price": 12, "median": 14,
               "gap_text": "-$2.00", "short": 2, "upside": 60, "pill": "$2.00 below", "position": "below", "peer_count": 1, "few": True}
        markup = render_to_string("components/comparison.html", {
            "rows": [row], "groups": [{"name": "Lunch", "rows": [row]}],
        })
        self.assertIn('data-group="below"', markup)
        self.assertIn('aria-controls="pc-sheet-1"', markup)
        self.assertIn('id="pc-sheet-1"', markup)
        self.assertIn('aria-label="Sort dishes"', markup)
        self.assertIn('>Nearby</button>', markup)
        self.assertIn('pc-nearby-count is-solo', markup)
        self.assertNotIn('only 1 place nearby', markup)
        self.assertNotIn('>Gap', markup)
        self.assertNotIn('+ Add Dish', markup)
        self.assertIn('data-dish="Soup &amp; salad"', markup)
        self.assertIn('data-short="2.00"', markup)
        self.assertIn('data-dish-sales="Soup &amp; salad"', markup)


class DesignGuardTests(SimpleTestCase):
    def test_design_budget(self):
        from io import StringIO
        from django.core.management import call_command

        call_command("check_design", stdout=StringIO())

    def test_new_inline_styles_and_literal_values_are_detected(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from .management.commands.check_design import counts

        with TemporaryDirectory() as tmp:
            page = Path(tmp) / "templates/test.html"
            page.parent.mkdir()
            page.write_text('<p style="color:#abc;font-size:13px">Example</p>')
            self.assertEqual(dict(counts(Path(tmp))), {
                "templates/test.html inline": 1,
                "templates/test.html colors": 1,
                "templates/test.html type": 1,
            })
