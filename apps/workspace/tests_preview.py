from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Organization, OrganizationMembership
from apps.activity.models import ActivityEvent
from apps.market_data.models import Venue
from apps.prospects.models import Prospect
from apps.restaurants.models import Restaurant
from apps.workspace.services import preview_prospects, preview_restaurants


User = get_user_model()


class ProspectPreviewTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(username="ian", password="staff-pass", is_staff=True)
        own_org = Organization.objects.create(name="Ian's workspace", slug="ians-workspace", created_by=self.staff)
        OrganizationMembership.objects.create(organization=own_org, user=self.staff, role="owner")
        Restaurant.objects.create(organization=own_org, name="Ian's restaurant", created_by=self.staff)

        inactive_owner = User.objects.create_user(username="beta-mothers@example.invalid", password=None, is_active=False)
        prospect_org = Organization.objects.create(name="Mother's Bistro & Bar", slug="mothers-bistro", created_by=inactive_owner)
        OrganizationMembership.objects.create(organization=prospect_org, user=inactive_owner, role="owner")
        self.prospect = Restaurant.objects.create(
            organization=prospect_org,
            name="Mother's Bistro & Bar",
            city="Portland",
            created_by=inactive_owner,
            venue=Venue.objects.create(google_place_id="mothers", name="Mother's Bistro & Bar", city="Portland"),
        )
        self.prospect_record = Prospect.objects.create(venue=self.prospect.venue, slug="mothers-bistro")

        active_owner = User.objects.create_user(username="customer@example.com", password="customer-pass")
        customer_org = Organization.objects.create(name="Customer", slug="customer", created_by=active_owner)
        OrganizationMembership.objects.create(organization=customer_org, user=active_owner, role="owner")
        self.customer = Restaurant.objects.create(
            organization=customer_org,
            name="Customer restaurant",
            created_by=active_owner,
            venue=Venue.objects.create(google_place_id="customer", name="Customer restaurant"),
        )
        self.client.force_login(self.staff)

    def test_allowlist_contains_inactive_prospect_workspaces_but_not_customers(self):
        names = set(preview_restaurants(self.staff).values_list("name", flat=True))
        self.assertIn("Mother's Bistro & Bar", names)
        self.assertNotIn("Customer restaurant", names)
        self.assertNotIn("Ian's restaurant", names)

    def test_allowlist_contains_an_orphan_workspace_without_a_user(self):
        orphan_org = Organization.objects.create(name="Unclaimed Bistro", slug="unclaimed-bistro")
        orphan = Restaurant.objects.create(
            organization=orphan_org,
            name="Unclaimed Bistro",
            venue=Venue.objects.create(google_place_id="unclaimed", name="Unclaimed Bistro"),
        )
        self.assertIn(orphan.pk, preview_restaurants(self.staff).values_list("pk", flat=True))

    def test_switcher_contains_the_actual_prospect_record(self):
        records = list(preview_prospects(self.staff))
        self.assertEqual([record.pk for record in records], [self.prospect_record.pk])
        self.assertEqual(records[0].venue.name, "Mother's Bistro & Bar")

    def test_staff_can_switch_and_owner_pages_use_the_selected_workspace(self):
        response = self.client.post(
            reverse("app-preview-switch"),
            {"restaurant_id": self.prospect.pk, "next": reverse("app-overview")},
            follow=True,
        )
        self.assertContains(response, "Mother's Bistro &amp; Bar")
        self.assertContains(response, "Prospect preview")
        self.assertContains(response, "read only")
        self.assertEqual(self.client.session["staff_preview_restaurant_id"], self.prospect.pk)
        self.assertTrue(ActivityEvent.objects.filter(event_type="staff_prospect_preview_started", restaurant=self.prospect).exists())

    def test_preview_is_read_only(self):
        self.client.post(reverse("app-preview-switch"), {"restaurant_id": self.prospect.pk})
        response = self.client.post(
            reverse("app-restaurant"),
            {"name": "Changed from preview", "city": "Portland"},
            follow=True,
        )
        self.assertContains(response, "read-only")
        self.prospect.refresh_from_db()
        self.assertEqual(self.prospect.name, "Mother's Bistro & Bar")

    def test_staff_console_can_open_a_known_customer_read_only(self):
        response = self.client.post(
            reverse("app-customer-preview-switch"),
            {"restaurant_id": self.customer.pk, "next": reverse("app-overview")},
            follow=True,
        )
        self.assertContains(response, "Prospect preview")
        self.assertContains(response, "Customer restaurant")
        self.assertEqual(self.client.session["staff_preview_restaurant_id"], self.customer.pk)
        self.assertTrue(self.client.session["staff_preview_include_customer"])
        self.assertTrue(ActivityEvent.objects.filter(event_type="staff_customer_preview_started", restaurant=self.customer).exists())

    def test_exit_preview_returns_to_staff_workspace(self):
        self.client.post(reverse("app-preview-switch"), {"restaurant_id": self.prospect.pk})
        response = self.client.post(reverse("app-preview-exit"), {"next": reverse("app-overview")}, follow=True)
        self.assertContains(response, "Exited prospect preview")
        self.assertContains(response, "Ian's restaurant")
        self.assertNotIn("staff_preview_restaurant_id", self.client.session)
        self.assertTrue(ActivityEvent.objects.filter(event_type="staff_prospect_preview_ended", restaurant=self.prospect).exists())

    def test_owners_cannot_switch_preview_workspaces(self):
        owner = User.objects.create_user(username="owner@example.com", password="owner-pass")
        self.client.force_login(owner)
        self.assertEqual(
            self.client.post(reverse("app-preview-switch"), {"restaurant_id": self.prospect.pk}).status_code,
            404,
        )

    def test_other_staff_accounts_cannot_switch_preview_workspaces(self):
        staff = User.objects.create_user(username="staff", password="staff-pass", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(
            self.client.post(reverse("app-preview-switch"), {"restaurant_id": self.prospect.pk}).status_code,
            404,
        )

    def test_unknown_workspace_does_not_set_preview_state(self):
        response = self.client.post(reverse("app-preview-switch"), {"restaurant_id": 999999}, follow=True)
        self.assertContains(response, "not available for preview")
        self.assertNotIn("staff_preview_restaurant_id", self.client.session)
