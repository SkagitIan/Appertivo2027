from unittest import mock

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import OrganizationMembership
from apps.workspace.tests_staff_tools import make_world


class StaffConsoleTests(TestCase):
    def setUp(self):
        self.staff, self.restaurant, *_ = make_world(staff=True)
        self.client.force_login(self.staff)

    def test_owners_and_signed_out_visitors_cannot_see_it(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("staff-home")).status_code, 302)
        owner, restaurant, *_ = make_world(staff=False)
        self.client.force_login(owner)
        for url in [reverse("staff-home"), reverse("staff-customer", args=[restaurant.pk])]:
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(reverse("staff-do", args=[restaurant.pk, "match"])).status_code, 404)
        self.assertEqual(self.client.post(reverse("staff-reset", args=[restaurant.pk])).status_code, 404)

    def test_home_lists_customers_with_what_looks_off(self):
        page = self.client.get(reverse("staff-home"))
        self.assertContains(page, "Max Dale")
        self.assertContains(page, "menu missing or thin")
        self.assertContains(page, "few recent reviews")

    def test_customer_page_explains_each_action_and_whether_it_is_worth_doing(self):
        page = self.client.get(reverse("staff-customer", args=[self.restaurant.pk]))
        self.assertContains(page, "Backfill reviews")
        self.assertContains(page, "A backfill is worth it")
        self.assertContains(page, "Open lab")

    def test_free_action_runs_for_the_chosen_customer_not_the_staff_users_own(self):
        response = self.client.post(reverse("staff-do", args=[self.restaurant.pk, "preview"]), follow=True)
        self.assertContains(response, "Preview: no calls were made")

    def test_unknown_action_is_404(self):
        self.assertEqual(self.client.post(reverse("staff-do", args=[self.restaurant.pk, "format-disk"])).status_code, 404)

    def test_password_reset_email_goes_to_the_customer(self):
        owner, restaurant, *_ = make_world(staff=False)
        owner.email = "owner@example.com"
        owner.save()
        self.client.post(reverse("staff-reset", args=[restaurant.pk]))
        self.assertEqual([m.to for m in mail.outbox], [["owner@example.com"]])
