import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import Mock, patch
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Organization, OrganizationMembership
from apps.competitive_analysis.models import AnalysisRun, CompetitorCandidate, EvidenceRecord, Finding, Menu, MenuItem, Metric, ResearchJob, RestaurantProfile, WorkflowExecution
from apps.competitive_analysis.services.analysis import analyze_customer_experience, analyze_menu_pricing, create_analysis_run, validate_run
from apps.competitive_analysis.services.menus import extract_menu_items, ingest_menu
from apps.competitive_analysis.services.policies import DataPolicyBlocked, require_provider_permission
from apps.competitive_analysis.services.costs import reserve_provider_budget
from apps.competitive_analysis.services.research import _competitor_search, _execute_stage, _restaurant_dna
from apps.competitive_analysis.services.reviews import normalize_reviews, record_review_coverage
from apps.competitive_analysis.services.sources import classify_source, discover_restaurant_sources
from apps.integrations.models import IntegrationRequest, ProviderDataPolicy
from apps.restaurants.models import ExternalBusinessIdentity, PlaceSnapshot, Restaurant, Review
from apps.integrations.services.places import GooglePlacesService, IntegrationNotConfigured


class IntelligenceTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="staff", password="test", is_staff=True)
        self.organization = Organization.objects.create(name="Test restaurant group", slug="test-group")
        self.restaurant = Restaurant.objects.create(organization=self.organization, name="Sample Kitchen", city="Mount Vernon", created_by=self.user)

    def test_policy_is_fail_closed_and_requires_retention(self):
        with override_settings(APPERTIVO_INTERNAL_TOOL_MODE=False):
            with self.assertRaises(DataPolicyBlocked):
                require_provider_permission("outscraper", "allow_store_content")
            with self.assertRaises(DataPolicyBlocked):
                require_provider_permission("google_places", "allow_store_content")

    def test_unknown_cost_blocks_paid_requests_before_spend(self):
        job = ResearchJob.objects.create(subject=self.restaurant, research_budget_usd=Decimal("5.00"))
        with override_settings(APPERTIVO_INTERNAL_TOOL_MODE=False):
            with self.assertRaises(DataPolicyBlocked):
                reserve_provider_budget(job, "", "Google Places")
        job.refresh_from_db()
        self.assertTrue(job.cost_unknown)
        self.assertIsNone(job.estimated_cost_usd)

    def test_internal_test_mode_allows_unknown_provider_cost(self):
        job = ResearchJob.objects.create(subject=self.restaurant)
        reserve_provider_budget(job, "", "Google Places")
        job.refresh_from_db()
        self.assertTrue(job.cost_unknown)
        self.assertIsNone(job.estimated_cost_usd)

    def test_internal_test_mode_allows_unknown_provider_cost(self):
        job = ResearchJob.objects.create(subject=self.restaurant)
        reserve_provider_budget(job, "", "Google Places")
        job.refresh_from_db()
        self.assertTrue(job.cost_unknown)
        self.assertIsNone(job.estimated_cost_usd)

    @override_settings(PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD="0.001", PLACES_STORE_RAW_RESPONSES=True)
    @patch("apps.integrations.services.places.requests.post")
    def test_google_autocomplete_uses_selector_mask_and_saves_response(self, post):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"suggestions": [{"placePrediction": {"placeId": "abc", "text": {"text": "Sample Kitchen"}}}]}
        post.return_value = response
        result = GooglePlacesService(api_key="test").autocomplete("Sample Kitchen Mount Vernon")
        self.assertEqual(result[0]["placePrediction"]["placeId"], "abc")
        headers = post.call_args.kwargs["headers"]
        self.assertEqual(headers["X-Goog-FieldMask"], "suggestions.placePrediction.placeId,suggestions.placePrediction.text.text,suggestions.placePrediction.structuredFormat")
        log = IntegrationRequest.objects.get(operation="autocomplete")
        self.assertEqual(log.raw_response["suggestions"][0]["placePrediction"]["placeId"], "abc")

    @override_settings(PLACES_TEXT_SEARCH_ESTIMATED_COST_USD="0.002", PLACES_STORE_RAW_RESPONSES=True)
    @patch("apps.integrations.services.places.requests.post")
    def test_text_search_uses_explicit_place_mask_and_saves_response(self, post):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"places": [{"id": "abc", "displayName": {"text": "Sample Kitchen"}}], "nextPageToken": "ignored"}
        post.return_value = response
        results = GooglePlacesService(api_key="test").search_text("restaurants near Mount Vernon", max_results=5)
        self.assertEqual(results[0]["id"], "abc")
        mask = post.call_args.kwargs["headers"]["X-Goog-FieldMask"]
        self.assertTrue(mask.startswith("places.id,places.displayName,places.formattedAddress"))
        self.assertNotIn("*", mask)
        log = IntegrationRequest.objects.get(operation="text_search")
        self.assertEqual(log.raw_response["places"][0]["id"], "abc")

    @override_settings(PLACES_TEXT_SEARCH_FIELDS="places.*", PLACES_TEXT_SEARCH_ESTIMATED_COST_USD="0.002")
    def test_google_field_masks_reject_wildcards(self):
        with self.assertRaises(ValueError):
            GooglePlacesService(api_key="test").search_text("restaurants near Mount Vernon")

    @override_settings(PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD="0.001", PLACES_STORE_RAW_RESPONSES=True)
    @patch("apps.integrations.services.places.requests.post")
    def test_google_autocomplete_saves_error_response(self, post):
        response = Mock()
        response.status_code = 403
        response.text = '{"error":{"status":"PERMISSION_DENIED"}}'
        response.json.return_value = {"error": {"status": "PERMISSION_DENIED", "message": "API key rejected"}}
        post.return_value = response
        with self.assertRaises(IntegrationNotConfigured):
            GooglePlacesService(api_key="test").autocomplete("Sample Kitchen")
        log = IntegrationRequest.objects.get(operation="autocomplete")
        self.assertEqual(log.status, "failed")
        self.assertEqual(log.response_metadata["http_status"], 403)
        self.assertEqual(log.raw_response["error"]["status"], "PERMISSION_DENIED")

    @override_settings(PLACES_DETAILS_ESTIMATED_COST_USD="0.01", PLACES_STORE_RAW_RESPONSES=True)
    @patch("apps.integrations.services.places.requests.get")
    def test_place_details_saves_raw_response_and_normalized_operations(self, get):
        self.restaurant.city = ""
        self.restaurant.region = ""
        self.restaurant.save(update_fields=["city", "region"])
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "name": "places/abc", "displayName": {"text": "Sample Kitchen"},
            "formattedAddress": "123 Main St, Mount Vernon, WA", "location": {"latitude": 48.42, "longitude": -122.33},
            "addressComponents": [
                {"longText": "Mount Vernon", "shortText": "Mount Vernon", "types": ["locality", "political"]},
                {"longText": "Washington", "shortText": "WA", "types": ["administrative_area_level_1", "political"]},
            ],
            "websiteUri": "https://sample.example", "businessStatus": "OPERATIONAL", "primaryType": "restaurant",
            "regularOpeningHours": {"weekdayDescriptions": ["Monday: 11:00 AM – 9:00 PM"]}, "dineIn": True,
            "rating": 4.7, "userRatingCount": 123, "priceLevel": "PRICE_LEVEL_MODERATE",
        }
        get.return_value = response
        snapshot = GooglePlacesService(api_key="test").get_details(self.restaurant, "abc")
        self.assertEqual(snapshot.raw_response["displayName"]["text"], "Sample Kitchen")
        self.assertEqual(snapshot.normalized_data["service_attributes"]["dineIn"], True)
        self.assertEqual(snapshot.normalized_data["city"], "Mount Vernon")
        self.assertEqual(snapshot.normalized_data["region"], "WA")
        self.restaurant.refresh_from_db()
        self.assertEqual(self.restaurant.city, "Mount Vernon")
        self.assertEqual(self.restaurant.region, "WA")
        self.assertEqual(snapshot.normalized_data["regular_opening_hours"]["weekdayDescriptions"][0], "Monday: 11:00 AM – 9:00 PM")
        self.assertIsNone(snapshot.retention_expires_at)
        self.assertIn("regularOpeningHours", snapshot.fields_requested)
        self.assertIn("regularOpeningHours", get.call_args.kwargs["headers"]["X-Goog-FieldMask"])

    @override_settings(PLACES_TEXT_SEARCH_ESTIMATED_COST_USD="0.002")
    @patch("apps.competitive_analysis.services.research.GooglePlacesService.search_text")
    def test_competitor_search_deduplicates_and_excludes_subject(self, search):
        ExternalBusinessIdentity.objects.create(restaurant=self.restaurant, provider="google_places", external_id="subject-place")
        RestaurantProfile.objects.create(restaurant=self.restaurant, primary_cuisine="pizza", concept="brewery")
        search.return_value = [
            {"id": "subject-place", "displayName": {"text": "Sample Kitchen"}, "formattedAddress": "subject"},
            {"id": "candidate-place", "displayName": {"text": "Other Kitchen"}, "formattedAddress": "other"},
            {"id": "candidate-place", "displayName": {"text": "Other Kitchen"}, "formattedAddress": "other"},
        ]
        job = ResearchJob.objects.create(subject=self.restaurant, initiated_by=self.user, research_budget_usd=Decimal("5.00"))
        result = _competitor_search(job, self.restaurant)
        self.assertEqual(len(result), 1)
        self.assertEqual(job.candidates.count(), 1)
        self.assertEqual(job.candidates.first().external_id, "candidate-place")

    def test_source_classification_covers_menu_ordering_reservation_and_social(self):
        self.assertEqual(classify_source("https://sample.example/menu", "Food menu"), "menu")
        self.assertEqual(classify_source("https://order.toasttab.com/sample", "Order online"), "online_ordering")
        self.assertEqual(classify_source("https://www.opentable.com/sample", "Reservations"), "reservation")
        self.assertEqual(classify_source("https://www.instagram.com/sample", "Instagram"), "social_media")

    @patch("apps.integrations.services.website_research.socket.getaddrinfo")
    @patch("apps.integrations.services.website_research.requests.get")
    def test_source_discovery_saves_explicit_source_records(self, get, getaddrinfo):
        self.restaurant.website = "https://sample.example"
        self.restaurant.save(update_fields=["website", "updated_at"])
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "text/html"}
        response.encoding = "utf-8"
        response.iter_content.return_value = [b'<a href="/menu">Menu</a><a href="https://www.instagram.com/sample">Instagram</a>']
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        get.return_value = response
        getaddrinfo.return_value = [(None, None, None, None, ("93.184.216.34", 0))]
        sources = discover_restaurant_sources(self.restaurant)
        self.assertEqual({source.source_type for source in sources}, {"official_website", "menu", "social_media"})
        self.assertEqual(self.restaurant.intelligence_sources.count(), 3)

    def test_menu_json_ld_extraction_deduplicates_and_parses_prices(self):
        item = {"@type": "MenuItem", "name": "House Burger", "description": "With cheddar", "offers": {"price": "14.50"}}
        html = f'<script type="application/ld+json">{json.dumps([item, item])}</script>'
        extracted = extract_menu_items(html)
        self.assertEqual(len(extracted), 1)
        self.assertEqual(extracted[0]["price"], Decimal("14.50"))

    def test_menu_ingest_preserves_conflicting_prices_and_sales_channel(self):
        policy = ProviderDataPolicy.objects.create(provider="official_website", allow_store_content=True, allow_derived_retention=True, retention_days=30)
        record = {"@type": "MenuItem", "name": "Soup", "offers": {"price": "7.00"}}
        source = f'<script type="application/ld+json">{json.dumps([record, {**record, "offers": {"price": "8.00"}}])}</script>'
        menu, rows = ingest_menu(self.restaurant, source_text=source, source_url="https://sample.example/menu", sales_channel="dine_in")
        self.assertEqual(menu.sales_channel, "dine_in")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.conflict_flag for row in rows))
        self.assertTrue(menu.source_evidence.expires_at)
        repeated_menu, repeated_rows = ingest_menu(self.restaurant, source_text=source, source_url="https://sample.example/menu", sales_channel="dine_in")
        self.assertEqual(menu.pk, repeated_menu.pk)
        self.assertEqual(len(repeated_rows), 2)

    def test_review_import_is_idempotent_and_period_is_explicit(self):
        published = timezone.now() - timedelta(days=10)
        record = {"provider": "outscraper", "external_id": "review-1", "rating": "5.0", "text": "Great", "published_at": published}
        self.assertEqual(normalize_reviews(self.restaurant, [record], start_date=published.date() - timedelta(days=1), end_date=timezone.now().date()), 1)
        self.assertEqual(normalize_reviews(self.restaurant, [record], start_date=published.date() - timedelta(days=1), end_date=timezone.now().date()), 0)
        self.assertEqual(Review.objects.filter(restaurant=self.restaurant).count(), 1)
        acquisition = record_review_coverage(self.restaurant, period_days=90, limit=50)
        self.assertFalse(acquisition.appears_complete)
        with self.assertRaises(ValueError):
            record_review_coverage(self.restaurant, period_days=45)

    def test_completed_workflow_is_not_run_twice(self):
        job = ResearchJob.objects.create(subject=self.restaurant, initiated_by=self.user)
        call = []
        def stage():
            call.append(True)
            return ["record:1"]
        first = _execute_stage(job, "sample_stage", 1, stage, restaurant=self.restaurant)
        second = _execute_stage(job, "sample_stage", 1, stage, restaurant=self.restaurant)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(len(call), 1)

    def test_ai_profile_rejects_unknown_evidence_identifier(self):
        EvidenceRecord.objects.create(restaurant=self.restaurant, provider="test", domain="identity", observed_at=timezone.now(), fact_key="name", fact_value={"name": "Sample Kitchen"}, may_send_to_ai=True, may_retain_derived=True)
        fake = {"structured_output": {"evidence_ids": [999], "primary_cuisine": "", "secondary_cuisines": [], "concept": "", "service_model": "", "price_position": "", "chain_status": "", "meal_periods": [], "revenue_channels": [], "audience": "", "dining_occasions": [], "signature_offerings": [], "unique_selling_propositions": [], "brand_positioning": ""}}
        with patch("apps.competitive_analysis.services.research.AIGateway") as gateway:
            gateway.return_value.generate.return_value = fake
            job = ResearchJob.objects.create(subject=self.restaurant, initiated_by=self.user, research_budget_usd=Decimal("5.00"))
            with self.assertRaisesRegex(ValueError, "outside the supplied records"):
                with override_settings(AI_COST_PER_MILLION_TOKENS={"openai": {"input": "1", "output": "1"}}):
                    _restaurant_dna(job, self.restaurant)

    def test_staff_interface_requires_staff_access(self):
        from django.test import Client
        client = Client()
        regular = get_user_model().objects.create_user(username="member", password="test")
        client.force_login(regular)
        response = client.get("/staff/research/")
        self.assertNotEqual(response.status_code, 200)
        client.force_login(self.user)
        self.assertEqual(client.get("/staff/research/").status_code, 200)

    @patch("apps.competitive_analysis.views.GooglePlacesService.autocomplete")
    def test_place_search_form_keeps_real_organization_and_starts_phase_two(self, autocomplete):
        from django.test import Client

        autocomplete.return_value = [{"placePrediction": {
            "placeId": "new-place",
            "text": {"text": "New Kitchen"},
            "structuredFormat": {"secondaryText": {"text": "Mount Vernon, WA"}},
        }}]
        OrganizationMembership.objects.create(organization=self.organization, user=self.user)
        client = Client()
        client.force_login(self.user)
        response = client.get("/staff/research/places/search/?q=New+Kitchen", HTTP_HX_REQUEST="true")
        self.assertContains(response, 'name="organization_id"')
        self.assertContains(response, 'name="run_analysis" value="on"')
        self.assertNotContains(response, 'name="organization_id" value="1"')
        self.assertNotContains(response, "organization_id', '1'")
        self.assertNotContains(response, "budget', '1000'")

    def test_staff_views_are_scoped_to_member_organizations(self):
        from django.test import Client

        other_user = get_user_model().objects.create_user(username="other-staff", password="test", is_staff=True)
        other_org = Organization.objects.create(name="Other group", slug="other-group")
        OrganizationMembership.objects.create(organization=other_org, user=other_user)
        job = ResearchJob.objects.create(subject=self.restaurant, initiated_by=self.user)
        other_restaurant = Restaurant.objects.create(organization=other_org, name="Other Kitchen", created_by=other_user)
        other_job = ResearchJob.objects.create(subject=other_restaurant, initiated_by=other_user)

        client = Client()
        client.force_login(other_user)
        self.assertNotContains(client.get("/staff/research/"), str(job.subject))
        self.assertContains(client.get("/staff/research/"), str(other_job.subject))
        self.assertEqual(client.get(f"/staff/research/jobs/{job.pk}/").status_code, 404)
        self.assertEqual(client.get(f"/staff/research/restaurants/{self.restaurant.pk}/").status_code, 404)

    def test_expiry_purge_clears_only_provider_managed_fields(self):
        self.restaurant.name = "Verified Restaurant Name"
        self.restaurant.address = "Provider supplied address"
        self.restaurant.provider_managed_fields = ["address"]
        self.restaurant.provider_data_expires_at = timezone.now() - timedelta(days=1)
        self.restaurant.save()
        call_command("purge_expired_intelligence", stdout=StringIO())
        self.restaurant.refresh_from_db()
        self.assertEqual(self.restaurant.name, "Verified Restaurant Name")
        self.assertEqual(self.restaurant.address, "")
        self.assertEqual(self.restaurant.provider_managed_fields, [])


class PhaseTwoAnalysisTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="phase-two-staff", password="test", is_staff=True)
        self.organization = Organization.objects.create(name="Phase Two Group", slug="phase-two-group")
        self.subject = Restaurant.objects.create(organization=self.organization, name="Subject Kitchen", city="Mount Vernon", created_by=self.user)

    def _job_with_competitors(self, count=3):
        job = ResearchJob.objects.create(subject=self.subject, initiated_by=self.user, status=ResearchJob.Status.COMPLETED, configuration={"review_period_days": 90})
        for index in range(count):
            restaurant = Restaurant.objects.create(organization=self.organization, name=f"Competitor {index}", city="Mount Vernon", created_by=self.user)
            candidate = CompetitorCandidate.objects.create(job=job, restaurant=restaurant, external_id=f"place-{index}", name=restaurant.name, classification=CompetitorCandidate.Classification.DIRECT, selected=True, confidence=Decimal("0.90"))
            menu = Menu.objects.create(restaurant=restaurant, source_url=f"https://example.com/{index}", sales_channel="dine_in", observed_at=timezone.now())
            MenuItem.objects.create(menu=menu, original_name="Meat Nachos", normalized_category="nachos", base_price=Decimal("16.00"), currency="USD")
        subject_menu = Menu.objects.create(restaurant=self.subject, source_url="https://example.com/subject", sales_channel="dine_in", observed_at=timezone.now())
        MenuItem.objects.create(menu=subject_menu, original_name="House Nachos", normalized_category="nachos", base_price=Decimal("17.00"), currency="USD", modifiers=[{"name": "protein", "price": "5.00", "selected": True}])
        return job

    def test_research_job_detail_uses_shared_appertivo_workspace(self):
        from django.test import Client

        OrganizationMembership.objects.create(organization=self.organization, user=self.user)
        job = ResearchJob.objects.create(subject=self.subject, initiated_by=self.user, research_budget_usd=Decimal("5.00"))
        client = Client()
        client.force_login(self.user)

        response = client.get(f"/staff/research/jobs/{job.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Appertivo home")
        self.assertContains(response, "Marketplace")
        self.assertContains(response, "Research workflow")
        self.assertContains(response, "Phase 2")

    def test_menu_modifier_is_included_and_three_restaurants_make_a_market_benchmark(self):
        job = self._job_with_competitors(3)
        run = create_analysis_run(job)
        result = analyze_menu_pricing(run)
        self.assertEqual(result.get("references") and len(result["references"]), 3)
        match = run.product_matches.first()
        self.assertEqual(match.subject_price, Decimal("22.00"))
        self.assertEqual(match.competitor_price, Decimal("16.00"))
        benchmark = run.metrics.get(key__startswith="price_benchmark_")
        self.assertEqual(benchmark.value_decimal, Decimal("16.0000"))
        finding = run.findings.get(domain="menu")
        self.assertNotIn("not a market median", " ".join(finding.limitations))

    def test_two_restaurants_are_pairwise_not_a_market_median(self):
        job = self._job_with_competitors(2)
        run = create_analysis_run(job)
        analyze_menu_pricing(run)
        finding = run.findings.get(domain="menu")
        self.assertIn("not a market median", " ".join(finding.limitations))

    def test_missing_reviews_cannot_create_numeric_sentiment_or_response_rate(self):
        job = self._job_with_competitors(2)
        run = create_analysis_run(job)
        result = analyze_customer_experience(run)
        self.assertEqual(result["status"], "partial")
        response_metrics = run.metrics.filter(key="response_rate")
        self.assertTrue(response_metrics.exists())
        self.assertTrue(all(metric.is_unknown for metric in response_metrics))
        self.assertFalse(run.findings.filter(domain="customer_experience").exists())

    def test_invalid_evidence_reference_downgrades_finding_before_publication(self):
        job = self._job_with_competitors(3)
        run = create_analysis_run(job)
        finding = Finding.objects.create(run=run, domain="test", title="Unsupported", description="Test", evidence_references=["evidence:999"], confidence=Decimal("0.8"))
        errors = validate_run(run)
        finding.refresh_from_db()
        self.assertTrue(errors)
        self.assertEqual(finding.status, Finding.Status.UNSUPPORTED)

    def test_analysis_tools_cannot_cross_organization_boundary(self):
        from apps.context_tools.registry import registry

        job = self._job_with_competitors(2)
        run = create_analysis_run(job)
        other_user = get_user_model().objects.create_user(username="other-phase-two-user", password="test", is_staff=True)
        other_org = Organization.objects.create(name="Other Phase Two Group", slug="other-phase-two-group")
        OrganizationMembership.objects.create(organization=other_org, user=other_user)
        with self.assertRaises(PermissionError):
            registry.invoke("get_analysis_run", {"analysis_run_id": str(run.pk)}, user=other_user, organization=other_org)

    def test_new_job_form_persists_end_to_end_phase_two_configuration(self):
        from django.test import Client

        OrganizationMembership.objects.create(organization=self.organization, user=self.user)
        client = Client()
        client.force_login(self.user)
        response = client.post("/staff/research/new/", {
            "restaurant_id": self.subject.pk,
            "organization_id": self.organization.pk,
            "review_period": "90",
            "max_competitors": "3",
            "budget": "5.00",
            "run_analysis": "on",
        })
        self.assertEqual(response.status_code, 302)
        job = ResearchJob.objects.latest("created_at")
        self.assertTrue(job.configuration["run_analysis"])
        self.assertIsNone(job.research_budget_usd)
        self.assertEqual(job.configuration["review_period_days"], 90)
        self.assertFalse(job.configuration["analysis_enable_ai"])

    def test_new_google_place_without_available_organization_shows_validation_instead_of_404(self):
        from django.test import Client

        client = Client()
        client.force_login(self.user)
        response = client.post("/staff/research/new/", {
            "selected_place_id": "new-place",
            "selected_place_name": "New Kitchen",
            "budget": "5.00",
            "max_competitors": "3",
            "review_period": "90",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No organization is available to this staff account")
        self.assertFalse(ResearchJob.objects.exists())
        self.assertFalse(Restaurant.objects.filter(name="New Kitchen").exists())

    @patch("apps.competitive_analysis.views.GooglePlacesService.autocomplete")
    @patch("apps.competitive_analysis.views.require_provider_permission")
    def test_superuser_can_create_first_workspace_and_google_place_through_form(self, permission, autocomplete):
        from django.test import Client

        self.organization.delete()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        permission.return_value = SimpleNamespace(allow_indefinite_retention=True, retention_days=365)
        autocomplete.return_value = [{"placePrediction": {
            "placeId": "new-place",
            "text": {"text": "New Kitchen"},
            "structuredFormat": {"secondaryText": {"text": "Mount Vernon, WA"}},
        }}]
        client = Client()
        client.force_login(self.user)

        search_response = client.get("/staff/research/places/search/?q=New+Kitchen", HTTP_HX_REQUEST="true")
        self.assertContains(search_response, "Your first research workspace will be created")
        self.assertNotContains(search_response, "Review days")
        self.assertNotContains(search_response, "Budget")
        self.assertNotContains(search_response, "disabled")

        response = client.post("/staff/research/new/", {
            "selected_place_id": "new-place",
            "selected_place_name": "New Kitchen",
            "budget": "5.00",
            "max_competitors": "3",
            "review_period": "90",
            "run_analysis": "on",
        })
        self.assertEqual(response.status_code, 302)
        restaurant = Restaurant.objects.get(name="New Kitchen")
        job = ResearchJob.objects.get(subject=restaurant)
        self.assertEqual(job.configuration["run_analysis"], True)
        self.assertTrue(ExternalBusinessIdentity.objects.filter(restaurant=restaurant, external_id="new-place").exists())

    def test_start_analysis_reuses_existing_unpublished_run(self):
        from django.test import Client

        OrganizationMembership.objects.create(organization=self.organization, user=self.user)
        job = ResearchJob.objects.create(subject=self.subject, initiated_by=self.user, status=ResearchJob.Status.COMPLETED)
        existing_run = AnalysisRun.objects.create(research_job=job, subject=self.subject)
        client = Client()
        client.force_login(self.user)
        with patch("apps.competitive_analysis.views.create_analysis_run") as create_run, patch("apps.competitive_analysis.views.run_analysis", return_value=existing_run):
            response = client.post(f"/staff/research/jobs/{job.pk}/analysis/start/")
        self.assertEqual(response.status_code, 302)
        create_run.assert_not_called()

    @patch("apps.competitive_analysis.views.run_analysis")
    @patch("apps.competitive_analysis.views.create_analysis_run")
    @patch("apps.competitive_analysis.views.run_research_job")
    def test_run_job_starts_phase_two_after_phase_one(self, run_research, create_run, execute_analysis):
        from django.test import Client

        OrganizationMembership.objects.create(organization=self.organization, user=self.user)
        job = ResearchJob.objects.create(subject=self.subject, initiated_by=self.user, configuration={"run_analysis": True, "analysis_enable_ai": False, "review_period_days": 90})
        job.status = ResearchJob.Status.COMPLETED
        job.save(update_fields=["status"])
        run_research.return_value = job
        analysis = SimpleNamespace(pk="analysis-id", status=AnalysisRun.Status.PENDING, get_status_display=lambda: "Published")
        create_run.return_value = analysis
        execute_analysis.return_value = analysis
        client = Client()
        client.force_login(self.user)
        response = client.post(f"/staff/research/jobs/{job.pk}/run/")
        self.assertEqual(response.status_code, 302)
        create_run.assert_called_once()
        execute_analysis.assert_called_once_with("analysis-id", publish=True)
