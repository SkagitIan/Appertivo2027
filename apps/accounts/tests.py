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

    def test_product_demo_and_menu_profit_preview_share_workspace_navigation(self):
        report = self.client.get("/tools/restaurant-competitive-analysis/")
        self.assertEqual(report.status_code, 200)
        self.assertContains(report, "DEMO REPORT · SAMPLE CONTENT")
        self.assertContains(report, "Competitors")
        self.assertContains(report, "Guest feedback")
        self.assertContains(report, "Local presence")
        self.assertContains(report, "All restaurants, ratings, findings, and comparisons on this page are fictional sample content.")

        menu_preview = self.client.get("/tools/menu-profit/")
        self.assertEqual(menu_preview.status_code, 200)
        self.assertContains(menu_preview, "COMING SOON")
        self.assertContains(menu_preview, "Back to Competitive Analysis")
        self.assertContains(menu_preview, "Marketplace")
