from django.test import TestCase
from django.urls import reverse
from apps.accounts.models import User

class OperationsDashboardTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username="dashboard-test-admin", email="dashboard@example.test", password="test-only-password")
        self.client.force_login(self.admin)

    def test_operations_dashboard_renders(self):
        response = self.client.get(reverse("admin:operations-dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Platform overview")
        self.assertContains(response, "Google Places requests")

    def test_admin_index_links_to_operations_dashboard(self):
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("admin:operations-dashboard"))
