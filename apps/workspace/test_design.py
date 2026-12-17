from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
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
