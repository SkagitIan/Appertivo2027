from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Organization, OrganizationMembership, ToolAccess
from apps.restaurants.models import Restaurant

from .models import AnalysisRun, Finding, ResearchJob


class ProductWorkspaceTests(TestCase):
    def setUp(self):
        self.url = reverse("product-workspace")
        self.owner = get_user_model().objects.create_user("owner")
        organization = Organization.objects.create(name="My restaurant", slug="my-restaurant")
        OrganizationMembership.objects.create(user=self.owner, organization=organization)
        self.restaurant = Restaurant.objects.create(organization=organization, name="My restaurant")

    def test_home_signup_creates_workspace_and_signs_the_owner_in(self):
        self.assertContains(self.client.get(reverse("home")), reverse("product-signup"))
        response = self.client.post(reverse("product-signup"), {
            "username": "newowner",
            "restaurant_name": "A new restaurant",
            "password1": "Example-pilot-passphrase-830!",
            "password2": "Example-pilot-passphrase-830!",
        }, follow=True)
        self.assertRedirects(response, self.url)
        self.assertContains(response, "A new restaurant")
        self.assertContains(response, "Locked")
        user = get_user_model().objects.get(username="newowner")
        self.assertTrue(Restaurant.objects.filter(
            name="A new restaurant",
            organization__memberships__user=user,
            organization__memberships__role=OrganizationMembership.Role.OWNER,
        ).exists())

    def test_guest_is_redirected_and_owner_cannot_switch_to_another_organization(self):
        self.assertRedirects(self.client.get(self.url), f"{reverse('product-login')}?next={self.url}")
        other = Organization.objects.create(name="Other", slug="other")
        other_restaurant = Restaurant.objects.create(name="Other restaurant", organization=other)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url, {"restaurant": other_restaurant.pk}).status_code, 404)

    def test_report_requires_access_and_only_returns_publication_ready_findings(self):
        job = ResearchJob.objects.create(subject=self.restaurant)
        run = AnalysisRun.objects.create(
            research_job=job, subject=self.restaurant, status=AnalysisRun.Status.PARTIAL,
            published_at=timezone.now(),
        )
        Finding.objects.create(
            run=run, domain="menu", title="Published menu finding",
            description="A scoped report finding.", status=Finding.Status.PUBLISHED,
        )
        Finding.objects.create(
            run=run, domain="menu", title="Private staff draft",
            description="A draft finding.",
        )
        self.client.force_login(self.owner)
        self.assertNotContains(self.client.get(self.url), "Published menu finding")

        ToolAccess.objects.create(restaurant=self.restaurant, tool=ToolAccess.Tool.COMPETITIVE_ANALYSIS)
        response = self.client.get(self.url)
        self.assertContains(response, "Published menu finding")
        self.assertContains(response, "Partial coverage")
        self.assertNotContains(response, "Private staff draft")

    def test_unlocked_pending_report_has_browsable_sections(self):
        ToolAccess.objects.create(restaurant=self.restaurant, tool=ToolAccess.Tool.COMPETITIVE_ANALYSIS)
        ResearchJob.objects.create(subject=self.restaurant, status=ResearchJob.Status.RUNNING)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.url, {"restaurant": self.restaurant.pk}), "Your competitive report is being prepared")
        self.assertContains(self.client.get(self.url), 'href="#menu"')

    def test_example_displays_actual_coverage_and_no_matched_prices(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("product-example"))
        self.assertContains(response, "Example report")
        self.assertContains(response, "5 of 12 selected competitors")
        self.assertContains(response, "No matched price comparisons")
