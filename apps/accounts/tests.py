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
        self.assertContains(response, "Know if your menu prices are right.")
        self.assertContains(response, "Adding a dish?")
        self.assertContains(response, "Appertivo")
        self.assertContains(response, "Coming soon")  # monitoring is not built
        self.assertContains(response, "site/css/appertivo.css")

    def test_homepage_uses_real_links_for_signup_and_login(self):
        response = self.client.get("/")
        self.assertContains(response, 'href="/signup/"')
        self.assertContains(response, 'href="/login/"')
        self.assertNotContains(response, "data-open=")

    def test_homepage_has_explicit_event_tracking_attributes(self):
        response = self.client.get("/")
        self.assertContains(response, 'data-track="cta_click"')

    def test_homepage_names_its_sample_restaurant(self):
        response = self.client.get("/")
        self.assertContains(response, "Sample Bistro")

    def test_homepage_uses_the_current_pricegap_plan_copy(self):
        response = self.client.get("/")
        self.assertContains(response, "Price a new menu item before you print it")
        self.assertContains(response, "Watchlist for the dishes that matter")

    def test_homepage_links_installable_app_manifest(self):
        response = self.client.get("/")
        self.assertContains(response, 'rel="manifest"')
        self.assertContains(response, 'name="theme-color"')

    def test_home_links_to_free_pricegap_comparison(self):
        self.assertContains(self.client.get("/"), 'href="/tools/restaurant-competitive-analysis/"')
        self.assertNotContains(self.client.get("/"), "/free-tools/")


class PublicInfoPageTests(SimpleTestCase):
    def test_info_pages_render(self):
        for path, text in [("/about/", "About us"), ("/privacy/", "Privacy policy"), ("/terms/", "Terms &amp; conditions")]:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, text)

    def test_footer_links_on_homepage(self):
        response = self.client.get("/")
        for href in ('href="/about/"', 'href="/privacy/"', 'href="/terms/"'):
            self.assertContains(response, href)

    def test_legal_pages_use_current_precise_policies(self):
        privacy = self.client.get("/privacy/")
        terms = self.client.get("/terms/")

        self.assertNotContains(privacy, "plain-language draft")
        self.assertNotContains(privacy, "not yet been reviewed")
        self.assertNotContains(terms, "plain-language draft")
        self.assertNotContains(terms, "not yet been reviewed")
        self.assertContains(privacy, "Service providers")
        self.assertContains(terms, "Payments are non-refundable")
        self.assertContains(terms, "State of Washington")


class SignupTests(TestCase):
    def post_signup(self, **overrides):
        data = {"name": "Maria Lopez", "restaurant_name": "Casa Maria", "email": "Maria@Example.com", "password": GOOD_PASSWORD, "agree_to_terms": True}
        data.update(overrides)
        return self.client.post("/signup/", data)

    def test_signup_page_renders(self):
        response = self.client.get("/signup/")
        self.assertContains(response, "Create your account")
        self.assertContains(response, 'href="/terms/"')
        self.assertContains(response, 'href="/privacy/"')
        self.assertNotContains(response, "Demo mode")

    def test_signup_requires_terms_acceptance(self):
        response = self.post_signup(agree_to_terms=False)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required")
        self.assertEqual(User.objects.count(), 0)

    def test_signup_creates_user_then_sends_to_onboarding(self):
        response = self.post_signup()
        self.assertRedirects(response, "/app/onboarding/", fetch_redirect_response=False)
        user = User.objects.get(username="maria@example.com")
        self.assertEqual(user.display_name, "Maria Lopez")
        self.assertEqual(Restaurant.objects.count(), 0)
        self.assertEqual(self.client.get("/app/onboarding/").status_code, 200)

    def test_signup_with_tool_link_remembers_interest(self):
        self.client.get("/signup/?tool=menu")
        self.post_signup()
        self.assertEqual(self.client.session["interest_tool"], "menu")

    def test_signup_ignores_unknown_tool(self):
        self.client.get("/signup/?tool=nonsense")
        self.post_signup()
        self.assertNotIn("interest_tool", self.client.session)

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
        response = self.post_signup(name="")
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


from django.core import mail
from django.test import override_settings


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", SITE_URL="https://example.test")
class TransactionalEmailTests(TestCase):
    def test_signup_sends_welcome_email(self):
        self.client.post("/signup/", {"name": "Maria Lopez", "email": "maria@example.com", "password": GOOD_PASSWORD, "agree_to_terms": True})
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["maria@example.com"])
        self.assertIn("Hi Maria", message.body)
        self.assertIn("https://example.test/app/", message.body)
        self.assertEqual(message.alternatives[0][1], "text/html")

    def test_signup_survives_mail_failure(self):
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.dummy.NoSuchBackend"):
            response = self.client.post("/signup/", {"name": "Sam", "email": "sam@example.com", "password": GOOD_PASSWORD, "agree_to_terms": True})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(email="sam@example.com").exists())

    def test_password_reset_email_and_flow(self):
        user = User.objects.create_user("owner@example.com", "owner@example.com", GOOD_PASSWORD)
        response = self.client.post("/password-reset/", {"email": "owner@example.com"})
        self.assertRedirects(response, "/password-reset/sent/")
        self.assertEqual(len(mail.outbox), 1)
        link = [line for line in mail.outbox[0].body.splitlines() if line.startswith("https://example.test/password-reset/")][0]
        path = link.replace("https://example.test", "")
        confirm = self.client.get(path, follow=True)
        self.assertContains(confirm, "New password")
        new_password = "another-solid-passphrase-77"
        done = self.client.post(confirm.request["PATH_INFO"], {"new_password1": new_password, "new_password2": new_password})
        self.assertRedirects(done, "/password-reset/done/")
        user.refresh_from_db()
        self.assertTrue(user.check_password(new_password))

    def test_password_reset_for_unknown_email_sends_nothing_and_does_not_reveal_it(self):
        response = self.client.post("/password-reset/", {"email": "nobody@example.com"})
        self.assertRedirects(response, "/password-reset/sent/")
        self.assertEqual(len(mail.outbox), 0)

    def test_login_page_links_to_reset(self):
        self.assertContains(self.client.get("/login/"), "/password-reset/")

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_reset_link_ignores_host_header(self):
        User.objects.create_user("owner@example.com", "owner@example.com", GOOD_PASSWORD)
        self.client.post("/password-reset/", {"email": "owner@example.com"}, HTTP_HOST="evil.test")
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("evil.test", mail.outbox[0].body)


class ContactFormTests(TestCase):
    def post(self, **over):
        data = {"name": "Ana", "email": "ana@example.com", "topic": "question", "message": "Does it work for a taqueria?", "website": ""}
        return self.client.post("/contact/", {**data, **over})

    def test_form_renders_and_message_is_saved_and_emailed(self):
        from django.core import mail

        from .models import ContactMessage

        self.assertContains(self.client.get("/contact/"), "Send message")
        self.assertContains(self.client.get("/contact/"), "ian@appertivo.com")
        response = self.post()
        self.assertRedirects(response, "/contact/", fetch_redirect_response=False)
        note = ContactMessage.objects.get()
        self.assertTrue(note.emailed)
        self.assertEqual(mail.outbox[0].to, ["ian@appertivo.com"])
        self.assertEqual(mail.outbox[0].extra_headers["Reply-To"], "ana@example.com")
        self.assertIn("taqueria", mail.outbox[0].body)

    def test_bad_input_and_honeypot_save_nothing(self):
        from .models import ContactMessage

        self.assertContains(self.post(email="nope"), "Enter a valid email")
        self.post(website="http://spam.example")
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_rate_limited_after_five(self):
        for _ in range(5):
            self.post()
        self.assertEqual(self.post().status_code, 429)


class BrandTests(TestCase):
    """Appertivo is the only name people see; "PriceGap" is retired."""

    def test_public_pages_do_not_use_the_old_name(self):
        for path in ("/", "/about/", "/privacy/", "/terms/", "/contact/", "/login/", "/signup/", "/resources/",
                     "/tools/restaurant-competitive-analysis/", "/manifest.webmanifest", "/offline/"):
            response = self.client.get(path, follow=True)
            if response.status_code == 200:
                self.assertNotIn("PriceGap", response.content.decode(), path)

    def test_unsent_outreach_drafts_are_renamed(self):
        from importlib import import_module
        from django.apps import apps
        from apps.market_data.models import Venue
        from apps.prospects.models import Prospect

        def draft(n, status):
            venue = Venue.objects.create(google_place_id=f"brand{n}", name=f"Cafe {n}")
            return Prospect.objects.create(venue=venue, slug=f"brand{n}", status=status, body="I built PriceGap.")

        unsent, sent = draft(1, "draft"), draft(2, "sent")
        import_module("apps.prospects.migrations.0003_rename_brand_in_drafts").rename(apps, None)
        unsent.refresh_from_db()
        sent.refresh_from_db()
        self.assertEqual((unsent.body, sent.body), ("I built Appertivo.", "I built PriceGap."))
