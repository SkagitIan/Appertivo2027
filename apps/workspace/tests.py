import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Organization, OrganizationMembership
from apps.specials.models import SpecialRequest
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
        for path in ["/app/", "/app/competitive-analysis/", "/app/tools/menu/", "/app/links/", "/app/restaurant/", "/app/settings/"]:
            response = self.client.get(path)
            self.assertRedirects(response, f"/login/?next={path}", fetch_redirect_response=False, msg_prefix=path)

    def test_owner_login_does_not_grant_staff_tools(self):
        user, _ = make_owner("owner@example.com", "Casa Uno")
        self.client.force_login(user)
        self.assertEqual(self.client.get("/staff/research/").status_code, 404)  # the old research pages are gone
        self.assertEqual(self.client.post("/app/staff/preview/").status_code, 404)
        self.assertIn("/admin/login/", self.client.get("/admin/")["Location"])


class OverviewTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno", display_name="Ana Ruiz")
        self.client.force_login(self.user)

    def test_overview_shows_real_name_restaurant_and_empty_states(self):
        response = self.client.get("/app/")
        self.assertContains(response, "Ana")
        self.assertContains(response, "Casa Uno")
        self.assertNotContains(response, "Foundation data is ready")
        self.assertNotContains(response, "Recent activity")
        for tool in ["Competitive Analysis", "PriceWatcher", "Menu Analysis", "Generate Specials", "Track Links", "Delivery Menu Autopilot"]:
            self.assertContains(response, tool)

    def test_overview_contains_no_prototype_sample_data(self):
        response = self.client.get("/app/")
        for fake in ["Bella", "142 clicks", "4 active", "3 ready", "Invoice processed", "Demo mode"]:
            self.assertNotContains(response, fake)

    def test_overview_marks_unbuilt_tools_as_coming_soon(self):
        response = self.client.get("/app/")
        self.assertContains(response, "Coming soon", count=2)

    def test_every_tool_has_a_first_step_button_on_the_overview(self):
        response = self.client.get("/app/")
        # With no menu or profile yet, the built tools ask for what they need instead.
        for cta in ["Complete your profile", "Upload an invoice", "Upload your menu", "Add your menu", "Create a tracking link"]:
            self.assertContains(response, cta)
        self.assertContains(response, 'class="tool-tile-cta"', count=6)

    def test_free_and_paid_tools_are_treated_identically(self):
        response = self.client.get("/app/")
        html = response.content.decode()
        self.assertNotIn("free-tool", html.replace("free-tools-app.css", ""))
        self.assertNotIn("FREE UTILITY", html)
        self.assertNotIn("CORE TOOL", html)
        self.assertEqual(html.count('<article class="tool-tile'), 6)
        nav = html[html.index('aria-label="PriceGap"'):html.index('aria-label="Account"')]
        for tool in ["Competitive Analysis", "PriceWatcher", "Menu Analysis", "Generate Specials", "Track Links", "Delivery Menu Autopilot"]:
            self.assertIn(tool, nav)
        from .tool_catalog import TOOLS
        for tool in TOOLS:
            self.assertIn(f'data-route="{tool["key"]}"', nav)
        self.assertEqual(nav.count('class="app-nav-item'), len(TOOLS) + 4)  # Overview, Price a new dish, Watch list and Explore

    def test_cards_say_what_data_is_missing(self):
        response = self.client.get("/app/")
        self.assertContains(response, "Needs your menu", count=2)  # Specials and Delivery
        self.assertContains(response, "Needs your profile", count=1)
        self.assertContains(response, 'href="/app/menu/">Add your menu')

    def test_overview_is_a_plain_left_aligned_page_without_banners(self):
        response = self.client.get("/app/")
        for gone in ["foundation-banner", "signal-v2", "activity-strip-v2"]:
            self.assertNotContains(response, gone)

    def test_users_never_see_another_organizations_data(self):
        other_user, other_restaurant = make_owner("b@example.com", "Other Diner")
        SpecialRequest.objects.create(restaurant=other_restaurant, ingredients="secret", input_hash="o", ideas=[{"name": "Other Diner special"}])
        for path in ["/app/", "/app/competitive-analysis/", "/app/restaurant/"]:
            response = self.client.get(path)
            self.assertNotContains(response, "Other Diner", msg_prefix=path)
            self.assertNotContains(response, "Drafted 1 special", msg_prefix=path)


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

    def test_user_without_restaurant_is_sent_to_onboarding(self):
        loner = User.objects.create_user(username="loner@example.com", password="x-test-pass-2027")
        self.client.force_login(loner)
        for path in ["/app/", "/app/restaurant/", "/app/settings/"]:
            self.assertRedirects(self.client.get(path), "/app/onboarding/", fetch_redirect_response=False, msg_prefix=path)

    def test_settings_updates_display_name(self):
        response = self.client.post("/app/settings/", {"display_name": "  Ana R  "})
        self.assertRedirects(response, "/app/settings/", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Ana R")

    def test_every_unbuilt_tool_has_its_own_page_with_a_first_step(self):
        for slug, first_step in [("pricewatcher", "upload an invoice"), ("menu", "upload your menu")]:
            response = self.client.get(f"/app/tools/{slug}/")
            self.assertContains(response, "is not available yet.", msg_prefix=slug)
            self.assertContains(response, f"Your first step: {first_step}.", msg_prefix=slug)

    def test_unknown_tool_and_retired_free_page_return_404(self):
        self.assertEqual(self.client.get("/app/tools/nope/").status_code, 404)
        self.assertEqual(self.client.get("/app/tools/free/").status_code, 404)

    def test_competitive_page_explains_no_self_serve_and_links_sample_only_when_published(self):
        response = self.client.get("/app/competitive-analysis/")
        self.assertNotContains(response, "/sample-report/")
        self.assertContains(response, "Add Competitive Analysis to your tools to get your report.")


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


# ---- Onboarding (Google Places is always mocked) ----
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import override_settings

from apps.integrations.models import ProviderDataPolicy
from apps.restaurants.models import ExternalBusinessIdentity
from apps.workspace.models import ToolSelection

PLACE_ID = "ChIJtestplace0001"
SUGGESTION = {"placePrediction": {"placeId": PLACE_ID, "structuredFormat": {
    "mainText": {"text": "Casa Maria"}, "secondaryText": {"text": "12 Main St, Mount Vernon, WA"}}}}
DETAILS = {"id": PLACE_ID, "displayName": {"text": "Casa Maria"}, "formattedAddress": "12 Main St, Mount Vernon, WA 98273, USA",
           "rating": 4.5, "userRatingCount": 120}


def fake_response(payload, status=200):
    response = mock.Mock(status_code=status, ok=status < 400, text="{}")
    response.json.return_value = payload
    response.headers = {}
    return response


@override_settings(PLACES_API_KEY="test-key", PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD="0.003", PLACES_DETAILS_ESTIMATED_COST_USD="0.02")
class OnboardingTests(TestCase):
    def setUp(self):
        call_command("ensure_google_places_policy", stdout=StringIO())
        self.user = User.objects.create_user(username="new@example.com", email="new@example.com", password="x-test-pass-2027", display_name="New Owner")
        self.client.force_login(self.user)

    def search(self):
        with mock.patch("apps.integrations.services.places.requests.post", return_value=fake_response({"suggestions": [SUGGESTION]})) as post:
            response = self.client.get("/app/onboarding/places/autocomplete/?q=casa")
        return response, post

    def test_policy_command_is_idempotent_and_uses_30_days(self):
        call_command("ensure_google_places_policy", stdout=StringIO())
        self.assertEqual(ProviderDataPolicy.objects.filter(provider="google_places").count(), 1)
        self.assertEqual(ProviderDataPolicy.objects.get(provider="google_places").retention_days, 30)

    def test_onboarding_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get("/app/onboarding/").status_code, 302)

    def test_short_query_makes_no_provider_call(self):
        with mock.patch("apps.integrations.services.places.requests.post") as post:
            response = self.client.get("/app/onboarding/places/autocomplete/?q=ca")
        self.assertEqual(response.json()["results"], [])
        post.assert_not_called()

    def test_autocomplete_returns_clean_results_with_attribution(self):
        response, _ = self.search()
        data = response.json()
        self.assertEqual(data["results"], [{"place_id": PLACE_ID, "name": "Casa Maria", "address": "12 Main St, Mount Vernon, WA"}])
        self.assertEqual(data["attribution"], "Google Maps")

    def test_provider_failure_gives_generic_error(self):
        import requests
        with mock.patch("apps.integrations.services.places.requests.post", side_effect=requests.ConnectionError("secret detail")):
            response = self.client.get("/app/onboarding/places/autocomplete/?q=casa")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret", response.content.decode())

    def test_confirm_only_accepts_places_that_were_suggested(self):
        response = self.client.post("/app/onboarding/places/confirm/", json.dumps({"place_id": "ChIJnotsuggested1"}), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Restaurant.objects.count(), 0)

    def test_confirm_creates_restaurant_and_free_tools(self):
        self.search()
        response = self.client.post("/app/onboarding/places/confirm/", json.dumps({"place_id": PLACE_ID}), content_type="application/json")
        self.assertTrue(response.json()["ok"])
        restaurant = Restaurant.objects.get()
        self.assertEqual(restaurant.name, "Casa Maria")
        self.assertTrue(ExternalBusinessIdentity.objects.filter(restaurant=restaurant, provider="google_places", external_id=PLACE_ID).exists())
        self.assertEqual(ToolSelection.objects.filter(organization=restaurant.organization, status="included").count(), 4)

    def test_second_account_cannot_claim_same_place(self):
        self.search()
        self.client.post("/app/onboarding/places/confirm/", json.dumps({"place_id": PLACE_ID}), content_type="application/json")
        other = User.objects.create_user(username="other@example.com", password="x-test-pass-2027")
        self.client.force_login(other)
        self.search()
        response = self.client.post("/app/onboarding/places/confirm/", json.dumps({"place_id": PLACE_ID}), content_type="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Restaurant.objects.count(), 1)

    def confirm_place(self):
        self.search()
        self.client.post("/app/onboarding/places/confirm/", json.dumps({"place_id": PLACE_ID}), content_type="application/json")
        return Restaurant.objects.get()

    def test_foundation_makes_one_details_call_with_session_token_and_explicit_mask(self):
        restaurant = self.confirm_place()
        with mock.patch("apps.integrations.services.places.requests.get", return_value=fake_response(DETAILS)) as get:
            first = self.client.post("/app/onboarding/foundation/")
            second = self.client.post("/app/onboarding/foundation/")
        self.assertTrue(first.json()["ok"])
        self.assertTrue(second.json()["ok"])
        self.assertEqual(get.call_count, 1)  # second request served from the stored copy
        kwargs = get.call_args.kwargs
        self.assertIn("sessionToken", kwargs["params"])
        mask = kwargs["headers"]["X-Goog-FieldMask"]
        self.assertNotIn("*", mask)
        snapshot = restaurant.place_snapshots.get()
        days = (snapshot.retention_expires_at - snapshot.retrieved_at).days
        self.assertIn(days, (29, 30))

    def test_foundation_failure_is_generic_and_keeps_restaurant(self):
        import requests
        restaurant = self.confirm_place()
        with mock.patch("apps.integrations.services.places.requests.get", side_effect=requests.Timeout("boom key=abc")):
            response = self.client.post("/app/onboarding/foundation/")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("abc", response.content.decode())
        self.assertTrue(Restaurant.objects.filter(pk=restaurant.pk).exists())

    def test_my_restaurant_shows_foundation_states(self):
        self.confirm_place()
        self.assertContains(self.client.get("/app/restaurant/"), "Not imported yet")
        with mock.patch("apps.integrations.services.places.requests.get", return_value=fake_response(DETAILS)):
            self.client.post("/app/onboarding/foundation/")
        page = self.client.get("/app/restaurant/")
        self.assertContains(page, "check_circle")
        self.assertContains(page, "Google Maps")

    def test_manual_entry_creates_restaurant_without_google(self):
        response = self.client.post("/app/onboarding/manual/", {"name": "Corner Cafe", "address": "1 A St", "city": "Anacortes", "region": "WA"})
        self.assertRedirects(response, "/app/onboarding/?step=tools", fetch_redirect_response=False)
        self.assertFalse(ExternalBusinessIdentity.objects.exists())
        self.assertContains(self.client.get("/app/restaurant/"), "Not linked to Google Maps")

    def test_tool_picker_prechecks_signup_tool_and_free_tools_always_included(self):
        self.client.post("/app/onboarding/manual/", {"name": "Corner Cafe", "address": "", "city": "", "region": ""})
        session = self.client.session
        session["interest_tool"] = "menu"
        session.save()
        page = self.client.get("/app/onboarding/?step=tools")
        self.assertContains(page, 'value="menu" data-price="29" checked')
        self.assertNotContains(page, 'value="pricewatcher" data-price="29" checked')
        self.client.post("/app/onboarding/tools/", {"tools": ["menu"]})
        org = Restaurant.objects.get().organization
        self.assertEqual(ToolSelection.objects.get(organization=org, tool_key="menu").source, "signup_link")
        self.assertEqual(ToolSelection.objects.filter(organization=org, status="included").count(), 4)

    def test_bundle_selects_all_paid_tools_and_skip_selects_none(self):
        self.client.post("/app/onboarding/manual/", {"name": "Corner Cafe", "address": "", "city": "", "region": ""})
        org = Restaurant.objects.get().organization
        self.client.post("/app/onboarding/tools/", {"bundle": "on"})
        self.assertEqual(ToolSelection.objects.filter(organization=org, status="selected").count(), 3)
        self.client.post("/app/onboarding/tools/", {"skip": "1"})
        self.assertEqual(ToolSelection.objects.filter(organization=org, status="selected").count(), 0)

    def test_dashboard_marks_tools_on_the_list(self):
        self.client.post("/app/onboarding/manual/", {"name": "Corner Cafe", "address": "", "city": "", "region": ""})
        self.client.post("/app/onboarding/tools/", {"tools": ["menu"]}, follow=True)
        page = self.client.get("/app/")
        self.assertContains(page, "toast-region")

    def test_owner_with_restaurant_skips_find_step(self):
        self.confirm_place()
        self.assertRedirects(self.client.get("/app/onboarding/"), "/app/", fetch_redirect_response=False)



class FeedbackTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("f@example.com", "Casa Uno")
        self.client.force_login(self.user)

    def test_owner_can_leave_feedback_and_lands_back_on_the_page(self):
        from .models import Feedback
        response = self.client.post("/app/feedback/", {"tool": "specials", "ref": "5", "verdict": "wrong", "note": "Closed last year", "next": "/app/specials/"})
        self.assertRedirects(response, "/app/specials/", fetch_redirect_response=False)
        item = Feedback.objects.get()
        self.assertEqual((item.organization, item.verdict, item.note), (self.restaurant.organization, "wrong", "Closed last year"))

    def test_bad_tool_or_verdict_is_404_and_outside_redirects_are_ignored(self):
        from .models import Feedback
        self.assertEqual(self.client.post("/app/feedback/", {"tool": "nope", "verdict": "wrong"}).status_code, 404)
        self.assertEqual(self.client.post("/app/feedback/", {"tool": "specials", "verdict": "bad"}).status_code, 404)
        response = self.client.post("/app/feedback/", {"tool": "specials", "verdict": "helpful", "next": "https://evil.example/"})
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)
        self.assertEqual(Feedback.objects.count(), 1)

    def test_signed_out_and_get_are_refused(self):
        self.assertEqual(self.client.get("/app/feedback/").status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post("/app/feedback/", {"tool": "specials", "verdict": "helpful"}).status_code, 302)
