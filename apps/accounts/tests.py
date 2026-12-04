from django.test import SimpleTestCase

class HomePageTests(SimpleTestCase):
    def test_homepage_describes_platform_without_claiming_tools_exist(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Focused tools for independent restaurant owners")
        self.assertContains(response, "Restaurant Competitive Analysis")
        self.assertContains(response, "COMING SOON")

    def test_homepage_has_explicit_event_tracking_attributes(self):
        response = self.client.get("/")
        self.assertContains(response, 'href="/tools/restaurant-competitive-analysis/"')
        self.assertContains(response, 'data-track="cta_click"')

    def test_product_demo_uses_new_report_navigation_and_legacy_preview_still_opens(self):
        report = self.client.get("/tools/restaurant-competitive-analysis/")
        self.assertEqual(report.status_code, 200)
        self.assertContains(report, "Example report · Fictional restaurant")
        self.assertContains(report, "Competitors")
        self.assertContains(report, "Guest feedback")
        self.assertContains(report, "Report sections")
        self.assertContains(report, "What stands out")

        menu_preview = self.client.get("/tools/menu-profit/")
        self.assertEqual(menu_preview.status_code, 200)
        self.assertContains(menu_preview, "COMING SOON")
        self.assertContains(menu_preview, "Back to Competitive Analysis")
        self.assertContains(menu_preview, "Marketplace")
