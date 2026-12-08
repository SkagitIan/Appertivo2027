import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Organization, OrganizationMembership
from apps.competitive_analysis.models import ResearchJob
from apps.restaurants.models import Restaurant

User = get_user_model()


def make_owner(email, restaurant_name, display_name="Owner"):
    user = User.objects.create_user(username=email, email=email, password="x-test-pass-2027", display_name=display_name)
    organization = Organization.objects.create(name=restaurant_name, slug=restaurant_name.lower().replace(" ", "-"), created_by=user)
    OrganizationMembership.objects.create(organization=organization, user=user, role=OrganizationMembership.Role.OWNER)
    restaurant = Restaurant.objects.create(organization=organization, name=restaurant_name, created_by=user)
    return user, restaurant


class AppAccessTests(TestCase):
    def test_every_app_page_redirects_anonymous_users_to_login(self):
        for path in ["/app/", "/app/competitive-analysis/", "/app/tools/menu/", "/app/restaurant/", "/app/settings/"]:
            response = self.client.get(path)
            self.assertRedirects(response, f"/login/?next={path}", fetch_redirect_response=False, msg_prefix=path)

    def test_owner_login_does_not_grant_staff_research_tools(self):
        user, _ = make_owner("owner@example.com", "Casa Uno")
        self.client.force_login(user)
        response = self.client.get("/staff/research/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])


class OverviewTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno", display_name="Ana Ruiz")
        self.client.force_login(self.user)

    def test_overview_shows_real_name_restaurant_and_empty_states(self):
        response = self.client.get("/app/")
        self.assertContains(response, "Ana")
        self.assertContains(response, "Casa Uno")
        self.assertContains(response, "Tell Appertivo about Casa Uno.")
        self.assertContains(response, "Nothing yet. Activity from your tools will show up here.")
        for tool in ["Competitive Analysis", "PriceWatcher", "Menu Analysis", "Generate Specials", "Track Links", "Delivery Comparisons"]:
            self.assertContains(response, tool)

    def test_overview_contains_no_prototype_sample_data(self):
        response = self.client.get("/app/")
        for fake in ["Bella", "142 clicks", "4 active", "3 ready", "Invoice processed", "Demo mode"]:
            self.assertNotContains(response, fake)

    def test_overview_marks_unbuilt_tools_as_coming_soon(self):
        response = self.client.get("/app/")
        self.assertContains(response, "Coming soon", count=5)
        self.assertContains(response, "Sample report", count=1)  # status pill on the one tool with something to open

    def test_every_tool_has_a_first_step_button_on_the_overview(self):
        response = self.client.get("/app/")
        for cta in ["See a sample report", "Upload an invoice", "Upload your menu", "Draft a special", "Create a tracking link", "Compare delivery fees"]:
            self.assertContains(response, cta)
        self.assertContains(response, 'class="tool-tile-cta"', count=6)

    def test_free_and_paid_tools_are_treated_identically(self):
        response = self.client.get("/app/")
        html = response.content.decode()
        self.assertNotIn("free-tool", html)
        self.assertNotIn("FREE UTILITY", html)
        self.assertNotIn("CORE TOOL", html)
        self.assertEqual(html.count('class="tool-tile"'), 6)
        nav = html[html.index('aria-label="Tools"'):html.index('aria-label="Account"')]
        for tool in ["Competitive Analysis", "PriceWatcher", "Menu Analysis", "Generate Specials", "Track Links", "Delivery Comparisons"]:
            self.assertIn(tool, nav)
        self.assertEqual(nav.count('class="app-nav-item'), 7)  # Overview + the six tools

    def test_overview_lists_users_research_jobs(self):
        ResearchJob.objects.create(subject=self.restaurant, status=ResearchJob.Status.COMPLETED)
        response = self.client.get("/app/")
        self.assertContains(response, "Casa Uno: completed.")
        self.assertNotContains(response, "Nothing yet.")

    def test_users_never_see_another_organizations_data(self):
        other_user, other_restaurant = make_owner("b@example.com", "Other Diner")
        ResearchJob.objects.create(subject=other_restaurant, status=ResearchJob.Status.FAILED)
        for path in ["/app/", "/app/competitive-analysis/", "/app/restaurant/"]:
            response = self.client.get(path)
            self.assertNotContains(response, "Other Diner", msg_prefix=path)
            self.assertNotContains(response, "Failed", msg_prefix=path)


class RestaurantAndSettingsTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno")
        self.other_user, self.other_restaurant = make_owner("b@example.com", "Other Diner")
        self.client.force_login(self.user)

    def test_restaurant_page_edits_only_the_users_own_restaurant(self):
        response = self.client.post("/app/restaurant/", {"name": "Casa Uno", "city": "Mount Vernon", "address": "1 Main St", "region": "WA", "postal_code": "98273", "phone": "", "website": "", "cuisine": "Mexican"})
        self.assertRedirects(response, "/app/restaurant/", fetch_redirect_response=False)
        self.restaurant.refresh_from_db()
        self.other_restaurant.refresh_from_db()
        self.assertEqual(self.restaurant.city, "Mount Vernon")
        self.assertEqual(self.restaurant.cuisine, "Mexican")
        self.assertEqual(self.other_restaurant.city, "")

    def test_restaurant_form_rejects_blank_name(self):
        response = self.client.post("/app/restaurant/", {"name": "", "city": "X"})
        self.assertEqual(response.status_code, 200)
        self.restaurant.refresh_from_db()
        self.assertEqual(self.restaurant.name, "Casa Uno")

    def test_restaurant_page_for_user_without_restaurant_shows_empty_state(self):
        loner = User.objects.create_user(username="loner@example.com", password="x-test-pass-2027")
        self.client.force_login(loner)
        response = self.client.get("/app/restaurant/")
        self.assertContains(response, "No restaurant is linked to this account.")

    def test_settings_updates_display_name(self):
        response = self.client.post("/app/settings/", {"display_name": "  Ana R  "})
        self.assertRedirects(response, "/app/settings/", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Ana R")

    def test_every_unbuilt_tool_has_its_own_page_with_a_first_step(self):
        for slug, first_step in [("pricewatcher", "upload an invoice"), ("menu", "upload your menu"), ("specials", "draft a special"), ("links", "create a tracking link"), ("delivery", "compare delivery fees")]:
            response = self.client.get(f"/app/tools/{slug}/")
            self.assertContains(response, "is not available yet.", msg_prefix=slug)
            self.assertContains(response, f"Your first step: {first_step}.", msg_prefix=slug)

    def test_unknown_tool_and_retired_free_page_return_404(self):
        self.assertEqual(self.client.get("/app/tools/nope/").status_code, 404)
        self.assertEqual(self.client.get("/app/tools/free/").status_code, 404)

    def test_competitive_page_links_sample_report_and_explains_no_self_serve(self):
        response = self.client.get("/app/competitive-analysis/")
        self.assertContains(response, "/tools/restaurant-competitive-analysis/")
        self.assertContains(response, "Self-serve analysis is not open yet.")


class PwaTests(TestCase):
    def test_manifest_is_installable(self):
        response = self.client.get("/manifest.webmanifest")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/manifest+json")
        data = json.loads(response.content)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], "/app/")
        sizes = {icon["sizes"] for icon in data["icons"]}
        self.assertTrue({"192x192", "512x512"} <= sizes)
        self.assertTrue(any(icon["purpose"] == "maskable" for icon in data["icons"]))

    def test_service_worker_is_root_scoped_uncached_and_only_handles_navigation(self):
        response = self.client.get("/sw.js")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/javascript")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        body = response.content.decode()
        self.assertIn("mode !== 'navigate'", body)
        self.assertIn("OFFLINE_URL", body)
        self.assertNotIn("cache.put", body)
        self.assertNotIn("addAll", body)

    def test_offline_page_renders(self):
        response = self.client.get("/offline/")
        self.assertContains(response, "You're offline.")
