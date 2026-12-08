from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.accounts.models import Organization, OrganizationMembership
from apps.restaurants.models import Restaurant

User = get_user_model()
GOOD_PASSWORD = "a-solid-passphrase-2027"


class HomePageTests(SimpleTestCase):
    def test_homepage_renders_new_design(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Run your restaurant with better information.")
        self.assertContains(response, "Restaurant Competitive Analysis")
        self.assertContains(response, "Coming soon")
        self.assertContains(response, "site/css/appertivo.css")

    def test_homepage_uses_real_links_for_signup_and_login(self):
        response = self.client.get("/")
        self.assertContains(response, 'href="/signup/"')
        self.assertContains(response, 'href="/login/"')
        self.assertNotContains(response, "data-open=")

    def test_homepage_has_explicit_event_tracking_attributes(self):
        response = self.client.get("/")
        self.assertContains(response, 'data-track="cta_click"')

    def test_homepage_marks_illustrative_numbers_as_examples(self):
        response = self.client.get("/")
        self.assertContains(response, "Example signals, not real restaurant data.")
        self.assertContains(response, "Previews above use example data")

    def test_homepage_links_installable_app_manifest(self):
        response = self.client.get("/")
        self.assertContains(response, 'rel="manifest"')
        self.assertContains(response, 'name="theme-color"')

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


class SignupTests(TestCase):
    def post_signup(self, **overrides):
        data = {"name": "Maria Lopez", "restaurant_name": "Casa Maria", "email": "Maria@Example.com", "password": GOOD_PASSWORD}
        data.update(overrides)
        return self.client.post("/signup/", data)

    def test_signup_page_renders(self):
        response = self.client.get("/signup/")
        self.assertContains(response, "Create your account")
        self.assertNotContains(response, "Demo mode")

    def test_signup_creates_owner_organization_and_restaurant_then_logs_in(self):
        response = self.post_signup()
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)
        user = User.objects.get(username="maria@example.com")
        self.assertEqual(user.email, "maria@example.com")
        self.assertEqual(user.display_name, "Maria Lopez")
        membership = OrganizationMembership.objects.get(user=user)
        self.assertEqual(membership.role, OrganizationMembership.Role.OWNER)
        self.assertEqual(membership.organization.name, "Casa Maria")
        restaurant = Restaurant.objects.get(organization=membership.organization)
        self.assertEqual(restaurant.name, "Casa Maria")
        self.assertEqual(restaurant.created_by, user)
        self.assertEqual(self.client.get("/app/").status_code, 200)

    def test_same_restaurant_name_gets_unique_organization_slug(self):
        self.post_signup()
        self.client.post("/logout/")
        self.post_signup(email="second@example.com")
        slugs = list(Organization.objects.values_list("slug", flat=True))
        self.assertEqual(len(slugs), 2)
        self.assertEqual(len(set(slugs)), 2)

    def test_duplicate_email_is_rejected_case_insensitively(self):
        self.post_signup()
        self.client.post("/logout/")
        response = self.post_signup(email="MARIA@example.com")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "An account with this email already exists")
        self.assertEqual(User.objects.count(), 1)

    def test_weak_password_is_rejected(self):
        response = self.post_signup(password="12345678")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(Organization.objects.count(), 0)

    def test_missing_fields_create_nothing(self):
        response = self.post_signup(restaurant_name="")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 0)


class LoginLogoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="chef@example.com", email="chef@example.com", password=GOOD_PASSWORD, display_name="Chef")

    def test_login_with_email_ignores_case_and_redirects_to_app(self):
        response = self.client.post("/login/", {"username": "Chef@Example.com", "password": GOOD_PASSWORD})
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)

    def test_wrong_password_shows_error_without_logging_in(self):
        response = self.client.post("/login/", {"username": "chef@example.com", "password": "wrong"})
        self.assertContains(response, "do not match")
        self.assertEqual(self.client.get("/app/").status_code, 302)

    def test_login_honors_safe_next_and_rejects_external_next(self):
        ok = self.client.post("/login/", {"username": "chef@example.com", "password": GOOD_PASSWORD, "next": "/app/settings/"})
        self.assertRedirects(ok, "/app/settings/", fetch_redirect_response=False)
        self.client.post("/logout/")
        bad = self.client.post("/login/", {"username": "chef@example.com", "password": GOOD_PASSWORD, "next": "https://evil.example/"})
        self.assertRedirects(bad, "/app/", fetch_redirect_response=False)

    def test_logout_requires_post(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/logout/").status_code, 405)
        response = self.client.post("/logout/")
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/app/").status_code, 302)

    def test_authenticated_visitors_skip_login_and_signup_pages(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get("/login/"), "/app/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/signup/"), "/app/", fetch_redirect_response=False)
