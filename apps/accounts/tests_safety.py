from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Organization, RateLimitHit
from apps.restaurants.models import Restaurant
from apps.specials.models import SpecialRequest
from apps.workspace.models import LinkClick, TrackedLink
from apps.workspace.tests import make_owner

User = get_user_model()


class RateLimitTests(TestCase):
    def test_login_is_limited_per_address(self):
        for _ in range(15):
            self.assertNotEqual(self.client.post("/login/", {"username": "x", "password": "y"}).status_code, 429)
        response = self.client.post("/login/", {"username": "x", "password": "y"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    def test_get_requests_are_not_counted(self):
        for _ in range(30):
            self.assertEqual(self.client.get("/login/").status_code, 200)
        self.assertEqual(RateLimitHit.objects.count(), 0)

    def test_limits_are_per_client(self):
        for _ in range(15):
            self.client.post("/login/", {"username": "x", "password": "y"}, HTTP_X_FORWARDED_FOR="1.1.1.1")
        self.assertEqual(self.client.post("/login/", {"username": "x", "password": "y"}, HTTP_X_FORWARDED_FOR="1.1.1.1").status_code, 429)
        self.assertNotEqual(self.client.post("/login/", {"username": "x", "password": "y"}, HTTP_X_FORWARDED_FOR="2.2.2.2").status_code, 429)


class HealthTests(TestCase):
    def test_healthz_reports_ok_and_leaks_nothing(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

    def test_contact_and_sitemap_pages(self):
        self.assertEqual(self.client.get("/contact/").status_code, 200)
        self.assertIn("/contact/", self.client.get("/sitemap.xml").content.decode())


class AccountDataTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("me@example.com", "Casa Uno")
        self.org = self.restaurant.organization
        link = TrackedLink.objects.create(organization=self.org, code="abc2345", name="Flyer", destination_url="https://casa.example")
        LinkClick.objects.create(link=link, source="flyer")
        SpecialRequest.objects.create(restaurant=self.restaurant, ingredients="halibut", input_hash="h", ideas=[{"name": "Dish"}])
        self.user.set_password("pw12345!")
        self.user.save()
        self.client.force_login(self.user)

    def test_export_contains_own_data_only(self):
        other_user, other = make_owner("other@example.com", "Other Place")
        body = self.client.get("/app/settings/export/").json()
        text = str(body)
        self.assertIn("Casa Uno", text)
        self.assertIn("halibut", text)
        self.assertIn("flyer", text)
        self.assertNotIn("Other Place", text)

    def test_delete_requires_password_and_confirmation(self):
        self.client.post("/app/settings/delete/", {"password": "wrong", "confirm": "DELETE"})
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.client.post("/app/settings/delete/", {"password": "pw12345!", "confirm": "nope"})
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_delete_removes_account_and_sole_organization(self):
        self.user.set_password("pw12345!")
        self.user.save()
        self.client.force_login(self.user)
        response = self.client.post("/app/settings/delete/", {"password": "pw12345!", "confirm": "delete"})
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertFalse(Organization.objects.filter(pk=self.org.pk).exists())
        self.assertFalse(Restaurant.objects.filter(pk=self.restaurant.pk).exists())
        self.assertFalse(TrackedLink.objects.exists())

    def test_staff_cannot_self_delete(self):
        self.user.is_staff = True
        self.user.set_password("pw12345!")
        self.user.save()
        self.client.force_login(self.user)
        self.client.post("/app/settings/delete/", {"password": "pw12345!", "confirm": "delete"})
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())


class EmailTemplateTests(TestCase):
    CONTEXTS = {
        "welcome": {"first_name": "Ana", "app_url": "https://x.test/app/"},
        "password_reset": {"reset_url": "https://x.test/reset/abc/"},
        "competitive_list": {"restaurant": "Casa Uno", "app_url": "https://x.test/app/", "reminder": False},
        "competitive_ready": {"restaurant": "Casa Uno", "app_url": "https://x.test/app/", "ready": True, "findings_ready": True, "needs_menu": True},
    }

    def test_every_email_renders_html_and_text_with_its_link(self):
        from django.template.loader import render_to_string
        for name, context in self.CONTEXTS.items():
            context = {"site_url": "https://x.test", **context}
            html = render_to_string(f"emails/{name}.html", context)
            text = render_to_string(f"emails/{name}.txt", context)
            link = context.get("app_url") or context.get("reset_url")
            self.assertIn(link, html, name)
            self.assertIn(link, text, name)
            self.assertIn("appertivo", html)

    def test_port_465_uses_implicit_tls_not_starttls(self):
        import importlib, os
        from unittest import mock
        from config import settings as cfg
        with mock.patch.dict(os.environ, {"EMAIL_PORT": "465", "EMAIL_HOST": "smtp.example.com"}):
            reloaded = importlib.reload(cfg)
            self.assertTrue(reloaded.EMAIL_USE_SSL)
            self.assertFalse(reloaded.EMAIL_USE_TLS)
        importlib.reload(cfg)


class CloudflareMailSettingsTests(TestCase):
    def test_cloudflare_host_fills_in_port_user_and_password_from_the_api_key(self):
        import importlib, os
        from unittest import mock
        from config import settings as cfg
        env = {"EMAIL_HOST": "smtp.mx.cloudflare.net", "CLOUDFLARE_API_KEY": "tok", "EMAIL_PORT": "", "EMAIL_HOST_PASSWORD": ""}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("EMAIL_PORT"); os.environ.pop("EMAIL_HOST_PASSWORD")
            r = importlib.reload(cfg)
            self.assertEqual((r.EMAIL_PORT, r.EMAIL_HOST_USER, r.EMAIL_HOST_PASSWORD, r.EMAIL_USE_SSL), (465, "api_token", "tok", True))
        importlib.reload(cfg)


class CloudflareRestBackendTests(TestCase):
    def message(self):
        from django.core.mail import EmailMultiAlternatives
        m = EmailMultiAlternatives("Hi", "plain", "Appertivo <hello@appertivo.com>", ["a@example.com"])
        m.attach_alternative("<p>html</p>", "text/html")
        return m

    def test_payload_carries_text_html_and_named_sender(self):
        from apps.accounts.cloudflare_email import build_payload
        payload = build_payload(self.message())
        self.assertEqual(payload["from"], {"address": "hello@appertivo.com", "name": "Appertivo"})
        self.assertEqual((payload["to"], payload["text"], payload["html"]), (["a@example.com"], "plain", "<p>html</p>"))

    def test_posts_to_the_account_endpoint_with_the_bearer_token(self):
        from unittest import mock
        from django.test import override_settings
        from apps.accounts.cloudflare_email import EmailBackend
        ok = mock.Mock(ok=True, status_code=200)
        with override_settings(CLOUDFLARE_API_KEY="tok", CLOUDFLARE_ACCOUNT_ID="acc1"), mock.patch("requests.post", return_value=ok) as post:
            self.assertEqual(EmailBackend().send_messages([self.message()]), 1)
        self.assertTrue(post.call_args.args[0].endswith("/accounts/acc1/email/sending/send"))
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer tok")

    def test_api_error_is_raised_with_status_and_never_the_token(self):
        from unittest import mock
        from django.test import override_settings
        from apps.accounts.cloudflare_email import CloudflareEmailError, EmailBackend
        bad = mock.Mock(ok=False, status_code=403, text="denied")
        with override_settings(CLOUDFLARE_API_KEY="tok", CLOUDFLARE_ACCOUNT_ID="acc1"), mock.patch("requests.post", return_value=bad), mock.patch("requests.get", side_effect=OSError):
            with self.assertRaises(CloudflareEmailError) as ctx:
                EmailBackend().send_messages([self.message()])
        self.assertIn("403", str(ctx.exception))
        self.assertNotIn("tok", str(ctx.exception))


class SentryDebugTests(TestCase):
    def test_only_staff_can_trigger_the_test_error(self):
        self.assertEqual(self.client.get("/sentry-debug/").status_code, 404)
        User = get_user_model()
        owner = User.objects.create_user(username="o@example.com", email="o@example.com", password="pw12345!")
        self.client.force_login(owner)
        self.assertEqual(self.client.get("/sentry-debug/").status_code, 404)
        staff = User.objects.create_user(username="s@example.com", email="s@example.com", password="pw12345!", is_staff=True)
        self.client.force_login(staff)
        self.client.raise_request_exception = False
        self.assertEqual(self.client.get("/sentry-debug/").status_code, 500)


class CloudflareGlobalKeyTests(TestCase):
    def test_global_key_uses_email_and_key_headers_instead_of_bearer(self):
        from django.test import override_settings
        from apps.accounts.cloudflare_email import _headers
        with override_settings(CLOUDFLARE_API_KEY="k", CLOUDFLARE_AUTH_EMAIL="me@example.com"):
            headers = _headers()
        self.assertEqual((headers["X-Auth-Email"], headers["X-Auth-Key"]), ("me@example.com", "k"))
        self.assertNotIn("Authorization", headers)
