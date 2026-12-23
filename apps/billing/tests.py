import json
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Organization
from apps.billing import access, fulfil, stripe_client
from apps.billing.models import BillingAccount, Purchase, StripeEvent
from apps.price_check.tests.test_owner import owner_with_venue

KEYS = dict(STRIPE_TEST_PROD_MON="", STRIPE_TEST_PROD_SUB="", STRIPE_PROD_1TIME="", STRIPE_PROD_SUB_ID="",
            STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_x", STRIPE_CATALOG_READY=True,
            STRIPE_PRICE_ONE_TIME="price_pass", STRIPE_PRICE_MONTHLY="price_month")


def price(monthly=False):
    return {"id": "price_month" if monthly else "price_pass", "active": True, "currency": "usd",
            "unit_amount": 2900 if monthly else 3900, "billing_scheme": "per_unit",
            "type": "recurring" if monthly else "one_time", "product": {"id": "prod_test", "active": True},
            "recurring": {"interval": "month", "interval_count": 1, "usage_type": "licensed"} if monthly else None}


def session(org=None, plan="one_time", sid="cs_test_1", paid=True, **extra):
    data = {"id": sid, "mode": "payment" if plan == "one_time" else "subscription", "payment_status": "paid" if paid else "unpaid",
            "metadata": {"plan": plan, **({"organization_id": str(org.pk)} if org else {})}, "client_reference_id": str(org.pk) if org else None,
            "customer": "cus_1", "customer_details": {"email": "buyer@example.com"}, "amount_total": 3900 if plan == "one_time" else 2900, "currency": "usd", "subscription": None}
    data.update(extra)
    return data


def sub(status="active", sid="sub_1", end=1_900_000_000, org=None, cancel=False):
    return {"id": sid, "customer": "cus_1", "status": status, "cancel_at_period_end": cancel, "metadata": {"organization_id": str(org.pk)} if org else {},
            "items": {"data": [{"current_period_end": end}]}}


class FulfilTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.org = self.restaurant.organization

    def test_one_time_purchase_gives_thirty_days_and_stacks(self):
        fulfil.record_checkout_session(session(self.org))
        first = BillingAccount.objects.get(organization=self.org).access_until
        self.assertGreater(first, timezone.now() + timezone.timedelta(days=29))
        fulfil.record_checkout_session(session(self.org, sid="cs_test_2"))
        self.assertGreater(BillingAccount.objects.get(organization=self.org).access_until, first + timezone.timedelta(days=29))

    def test_the_same_session_is_never_applied_twice(self):
        fulfil.record_checkout_session(session(self.org))
        first = BillingAccount.objects.get(organization=self.org).access_until
        fulfil.record_checkout_session(session(self.org))
        self.assertEqual(BillingAccount.objects.get(organization=self.org).access_until, first)

    def test_unpaid_session_gives_nothing(self):
        fulfil.record_checkout_session(session(self.org, paid=False))
        self.assertFalse(BillingAccount.objects.filter(organization=self.org).exists())

    def test_public_purchase_waits_for_a_claim(self):
        purchase = fulfil.record_checkout_session(session())
        self.assertIsNone(purchase.organization)
        self.assertFalse(access.pass_active(self.org))
        self.assertTrue(fulfil.claim(purchase, self.org))
        self.assertTrue(access.pass_active(self.org))

    def test_a_claimed_purchase_cannot_be_taken_by_another_organization(self):
        purchase = fulfil.record_checkout_session(session(self.org))
        other = Organization.objects.create(name="Other", slug="other")
        self.assertFalse(fulfil.claim(purchase, other))

    def test_subscription_uses_period_end_from_the_items(self):
        data = session(self.org, plan="monthly", sid="cs_test_m", subscription=sub(org=self.org))
        fulfil.record_checkout_session(data)
        account = BillingAccount.objects.get(organization=self.org)
        self.assertEqual(account.monitoring_status, "active")
        self.assertEqual(int(account.monitoring_until.timestamp()), 1_900_000_000)
        self.assertTrue(access.monitoring_active(self.org))

    def test_subscription_events_follow_cancel_and_failure(self):
        fulfil.record_checkout_session(session(self.org, plan="monthly", sid="cs_test_m", subscription=sub(org=self.org)))
        fulfil.sync_subscription(sub(status="past_due", org=self.org))
        self.assertEqual(BillingAccount.objects.get(organization=self.org).monitoring_status, "past_due")
        self.assertTrue(access.monitoring_active(self.org))  # Stripe is still retrying
        fulfil.sync_subscription(sub(status="active", org=self.org, cancel=True))
        self.assertTrue(BillingAccount.objects.get(organization=self.org).cancel_at_period_end)
        fulfil.handle_event({"id": "evt_del", "type": "customer.subscription.deleted", "data": {"object": sub(org=self.org)}})
        self.assertEqual(BillingAccount.objects.get(organization=self.org).monitoring_status, "canceled")
        self.assertFalse(access.monitoring_active(self.org))

    def test_events_are_applied_once(self):
        event = {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": session(self.org)}}
        self.assertEqual(fulfil.handle_event(event), "applied")
        self.assertEqual(fulfil.handle_event(event), "duplicate")
        self.assertEqual(fulfil.handle_event({"id": "evt_2", "type": "charge.refunded", "data": {"object": {}}}), "ignored")
        self.assertEqual(StripeEvent.objects.count(), 2)

    def test_a_failed_event_is_not_remembered_so_stripe_can_retry(self):
        with mock.patch.dict(fulfil.HANDLERS, {"checkout.session.completed": mock.Mock(side_effect=RuntimeError("boom"))}):
            with self.assertRaises(RuntimeError):
                fulfil.handle_event({"id": "evt_x", "type": "checkout.session.completed", "data": {"object": {}}})
        self.assertFalse(StripeEvent.objects.filter(event_id="evt_x").exists())

    @override_settings(BILLING_ENFORCED=True)
    def test_access_only_needs_a_plan_when_billing_is_enforced(self):
        self.assertFalse(access.has_access(self.org))
        self.assertTrue(access.has_access(self.org, user=mock.Mock(is_staff=True)))
        fulfil.record_checkout_session(session(self.org))
        self.assertTrue(access.has_access(self.org))

    def test_access_is_open_while_billing_is_off(self):
        self.assertTrue(access.has_access(self.org))


@override_settings(**KEYS)
class CheckoutTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.org = self.restaurant.organization
        self.fake = mock.Mock()
        self.fake.v1.prices.retrieve.side_effect = lambda pid, **kwargs: price(pid == "price_month")
        self.fake.v1.checkout.sessions.create.return_value = {"url": "https://checkout.stripe.com/c/pay/x"}
        self.fake.v1.customers.create.return_value = {"id": "cus_new"}
        patcher = mock.patch.object(stripe_client, "client", return_value=self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def params(self):
        return self.fake.v1.checkout.sessions.create.call_args.kwargs["params"]

    @override_settings(STRIPE_PROD_1TIME="prod_test", STRIPE_PRICE_ONE_TIME="")
    def test_railway_product_is_resolved_only_on_checkout(self):
        self.client.get("/")
        self.fake.v1.prices.list.assert_not_called()
        self.fake.v1.prices.list.return_value.auto_paging_iter.return_value = [price(True), price()]
        self.client.post("/billing/buy/one_time/")
        self.assertEqual(self.params()["line_items"][0]["price"], "price_pass")

    @override_settings(STRIPE_PROD_SUB_ID="prod_test", STRIPE_PRICE_MONTHLY="")
    def test_monthly_product_requires_one_matching_price(self):
        offers = self.fake.v1.prices.list.return_value.auto_paging_iter
        for bad in ([], [price()], [price(True), price(True)], [dict(price(True), currency="eur")],
                    [dict(price(True), unit_amount=3900)], [dict(price(True), active=False)],
                    [dict(price(True), product="prod_wrong")],
                    [dict(price(True), recurring=dict(price(True)["recurring"], interval_count=2))]):
            offers.return_value = bad
            with self.assertRaises(stripe_client.BillingUnavailable):
                stripe_client.create_checkout("monthly")
        self.fake.v1.checkout.sessions.create.assert_not_called()
        offers.return_value = [price(True)]
        stripe_client.create_checkout("monthly")
        self.assertEqual(self.params()["line_items"][0]["price"], "price_month")

    @override_settings(STRIPE_TEST_PROD_MON="prod_pass", STRIPE_TEST_PROD_SUB="prod_sub",
                       STRIPE_PROD_SUB_ID="prod_live_sub", STRIPE_PROD_1TIME="prod_live_pass")
    def test_separate_sandbox_and_live_catalogs(self):
        self.assertEqual(stripe_client.product_id("one_time"), "prod_pass")
        self.assertEqual(stripe_client.product_id("monthly"), "prod_sub")
        self.assertFalse(stripe_client.price_id("monthly"))
        with override_settings(STRIPE_SECRET_KEY="sk_live_placeholder"):
            self.assertEqual(stripe_client.product_id("one_time"), "prod_live_pass")
            self.assertEqual(stripe_client.product_id("monthly"), "prod_live_sub")
        with override_settings(STRIPE_TEST_PROD_MON=""):
            self.assertFalse(stripe_client.configured("one_time"))
        with override_settings(STRIPE_CATALOG_READY=False):
            self.assertFalse(stripe_client.configured())

    def test_explicit_price_with_wrong_amount_is_rejected(self):
        self.fake.v1.prices.retrieve.side_effect = None
        self.fake.v1.prices.retrieve.return_value = dict(price(), unit_amount=3000)
        with self.assertRaises(stripe_client.BillingUnavailable):
            stripe_client.create_checkout("one_time")
        self.fake.v1.checkout.sessions.create.assert_not_called()

    def test_public_one_time_checkout_has_no_customer_yet(self):
        response = self.client.post("/billing/buy/one_time/")
        self.assertRedirects(response, "https://checkout.stripe.com/c/pay/x", fetch_redirect_response=False)
        params = self.params()
        self.assertEqual(params["mode"], "payment")
        self.assertEqual(params["line_items"], [{"price": "price_pass", "quantity": 1}])
        self.assertEqual(params["customer_creation"], "always")
        self.assertNotIn("customer", params)
        self.assertIn("{CHECKOUT_SESSION_ID}", params["success_url"])

    def test_public_monthly_checkout_is_a_subscription(self):
        self.client.post("/billing/buy/monthly/")
        params = self.params()
        self.assertEqual(params["mode"], "subscription")
        self.assertEqual(params["line_items"][0]["price"], "price_month")
        self.assertNotIn("customer_creation", params)
        self.assertEqual(params["subscription_data"]["metadata"]["plan"], "monthly")

    def test_signed_in_checkout_is_tied_to_the_organization(self):
        self.client.force_login(self.user)
        self.client.post("/billing/buy/monthly/")
        params = self.params()
        self.assertEqual(params["client_reference_id"], str(self.org.pk))
        self.assertEqual(params["customer"], "cus_new")
        self.assertEqual(params["metadata"]["organization_id"], str(self.org.pk))
        self.assertEqual(BillingAccount.objects.get(organization=self.org).stripe_customer_id, "cus_new")

    def test_checkout_needs_post_and_a_known_plan(self):
        self.assertEqual(self.client.get("/billing/buy/one_time/").status_code, 405)
        self.assertEqual(self.client.post("/billing/buy/forever/").status_code, 400)

    def test_already_monitoring_goes_to_manage(self):
        BillingAccount.objects.create(organization=self.org, monitoring_status="active")
        self.client.force_login(self.user)
        response = self.client.post("/billing/buy/monthly/")
        self.assertRedirects(response, "/app/subscription/", fetch_redirect_response=False)
        self.fake.v1.checkout.sessions.create.assert_not_called()

    def test_stripe_failure_is_a_calm_message(self):
        self.fake.v1.checkout.sessions.create.side_effect = RuntimeError("stripe down")
        response = self.client.post("/billing/buy/one_time/", follow=True)
        self.assertContains(response, "couldn&#x27;t start checkout")

    def test_return_page_for_a_signed_in_owner_applies_the_payment(self):
        self.client.force_login(self.user)
        self.fake.v1.checkout.sessions.retrieve.return_value = session()
        response = self.client.get("/billing/done/?session_id=cs_test_1")
        self.assertRedirects(response, "/app/price-check/", fetch_redirect_response=False)
        self.assertTrue(access.pass_active(self.org))

    def test_return_page_when_signed_out_asks_to_make_an_account_then_claims(self):
        self.fake.v1.checkout.sessions.retrieve.return_value = session()
        page = self.client.get("/billing/done/?session_id=cs_test_1")
        self.assertContains(page, "Create my account")
        self.client.force_login(self.user)
        self.client.get("/app/")  # the owner app claims what was paid for
        self.assertTrue(access.pass_active(self.org))

    @override_settings(STRIPE_PROD_1TIME="prod_test")
    def test_foreign_session_cannot_grant_access(self):
        self.fake.v1.checkout.sessions.retrieve.return_value = session(self.org)
        self.client.get("/billing/done/?session_id=cs_test_foreign")
        self.assertFalse(Purchase.objects.exists())

    def test_return_page_ignores_junk(self):
        self.assertRedirects(self.client.get("/billing/done/?session_id=nope"), "/", fetch_redirect_response=False)

    def test_management_flows_use_only_owner_account(self):
        from apps.accounts.models import OrganizationMembership

        self.client.force_login(self.user)
        account = BillingAccount.objects.create(organization=self.org, stripe_customer_id="cus_1",
            stripe_subscription_id="sub_1", monitoring_status="active")
        create = self.fake.v1.billing_portal.sessions.create
        create.return_value = {"url": "https://billing.stripe.com/p/x"}
        self.assertContains(self.client.get("/app/subscription/"), "Cancel subscription")
        self.client.post("/billing/portal/", {"action": "cancel", "subscription": "sub_other"})
        self.assertEqual(create.call_args.kwargs["params"]["flow_data"]["subscription_cancel"], {"subscription": "sub_1"})
        self.client.post("/billing/portal/", {"action": "card"})
        self.assertEqual(create.call_args.kwargs["params"]["flow_data"]["type"], "payment_method_update")
        account.monitoring_status = "canceled"
        account.save()
        self.assertContains(self.client.get("/app/subscription/"), "View billing history")
        self.client.post("/billing/portal/", {"action": "cancel"})
        OrganizationMembership.objects.filter(user=self.user).update(role="member")
        self.assertEqual(self.client.post("/billing/portal/").status_code, 403)
        self.assertEqual(create.call_count, 2)

    def test_portal_needs_a_customer(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.post("/billing/portal/"), "/app/subscription/", fetch_redirect_response=False)
        BillingAccount.objects.create(organization=self.org, stripe_customer_id="cus_1")
        self.fake.v1.billing_portal.sessions.create.return_value = {"url": "https://billing.stripe.com/p/x"}
        response = self.client.post("/billing/portal/")
        self.assertRedirects(response, "https://billing.stripe.com/p/x", fetch_redirect_response=False)
        self.assertEqual(self.fake.v1.billing_portal.sessions.create.call_args.kwargs["params"]["customer"], "cus_1")


@override_settings(STRIPE_SECRET_KEY="", STRIPE_PRICE_ONE_TIME="", STRIPE_PRICE_MONTHLY="")
class NotConfiguredTests(TestCase):
    def test_nothing_can_be_bought_without_keys(self):
        response = self.client.post("/billing/buy/one_time/", follow=True)
        self.assertContains(response, "aren&#x27;t switched on")

    def test_home_says_not_on_sale(self):
        page = self.client.get("/").content.decode()
        self.assertIn("Appertivo is free during early access", page)
        self.assertNotIn("Buy 30-day pass", page)

    def test_webhook_is_off_without_a_secret(self):
        self.assertEqual(self.client.post("/stripe/webhook/", data="{}", content_type="application/json").status_code, 404)


@override_settings(**KEYS)
class OnSaleTests(TestCase):
    def test_home_shows_buy_buttons(self):
        page = self.client.get("/").content.decode()
        self.assertIn("Buy 30-day pass", page)
        self.assertIn("Start monitoring", page)

    def test_subscription_page_shows_plan_state(self):
        user, restaurant, _ = owner_with_venue()
        self.client.force_login(user)
        fulfil.record_checkout_session(session(restaurant.organization, plan="monthly", sid="cs_m", subscription=sub(org=restaurant.organization)))
        BillingAccount.objects.filter(organization=restaurant.organization).update(stripe_customer_id="cus_1")
        page = self.client.get("/app/subscription/").content.decode()
        self.assertIn("Monitoring is on.", page)
        self.assertIn("Manage plan", page)


@override_settings(**KEYS)
class WebhookTests(TestCase):
    def post(self, body="{}", signature="t=1,v1=bad"):
        return self.client.post("/stripe/webhook/", data=body, content_type="application/json", HTTP_STRIPE_SIGNATURE=signature)

    def test_a_bad_signature_is_rejected(self):
        self.assertEqual(self.post().status_code, 400)
        self.assertEqual(StripeEvent.objects.count(), 0)

    def test_a_valid_event_is_applied(self):
        user, restaurant, _ = owner_with_venue()
        event = {"id": "evt_ok", "type": "checkout.session.completed", "data": {"object": session(restaurant.organization)}}
        with mock.patch("stripe.Webhook.construct_event", return_value=event):
            self.assertEqual(self.post().status_code, 200)
        self.assertTrue(access.pass_active(restaurant.organization))

    def test_a_handler_error_answers_500_so_stripe_retries(self):
        event = {"id": "evt_err", "type": "checkout.session.completed", "data": {"object": {}}}
        with mock.patch("stripe.Webhook.construct_event", return_value=event):
            self.assertEqual(self.post().status_code, 500)

    @override_settings(STRIPE_PROD_1TIME="prod_test")
    def test_signed_checkout_event_is_converted_from_sdk_and_scoped(self):
        import hashlib, hmac, time

        org = owner_with_venue()[1].organization
        for app in ("other", "pricegap"):
            obj = session(org, metadata={"plan": "one_time", "application": app})
            body = json.dumps({"id": "evt_" + app, "object": "event", "type": "checkout.session.completed",
                               "data": {"object": obj}})
            stamp = str(int(time.time()))
            digest = hmac.new(b"whsec_x", f"{stamp}.{body}".encode(), hashlib.sha256).hexdigest()
            self.assertEqual(self.post(body, f"t={stamp},v1={digest}").status_code, 200)
            self.assertEqual(access.pass_active(org), app == "pricegap")

    @override_settings(STRIPE_TEST_PROD_SUB="prod_test")
    def test_signed_subscription_lifecycle(self):
        import hashlib, hmac, time

        org = owner_with_venue()[1].organization
        account = BillingAccount.objects.create(organization=org, stripe_customer_id="cus_1")
        for change in ("created", "updated", "deleted"):
            obj = sub(cancel=change == "updated")
            obj["object"] = "subscription"
            obj["metadata"]["application"] = "pricegap"
            body = json.dumps({"id": "evt_" + change, "object": "event", "type": "customer.subscription." + change,
                               "data": {"object": obj}})
            stamp = str(int(time.time()))
            digest = hmac.new(b"whsec_x", f"{stamp}.{body}".encode(), hashlib.sha256).hexdigest()
            self.assertEqual(self.post(body, f"t={stamp},v1={digest}").status_code, 200)
            account.refresh_from_db()
            self.assertEqual(account.monitoring_status, "canceled" if change == "deleted" else "active")
            self.assertEqual(account.cancel_at_period_end, change == "updated")

    def test_the_real_signature_check_runs(self):
        import hashlib, hmac, time

        body = json.dumps({"id": "evt_sig", "object": "event", "type": "charge.refunded", "data": {"object": {}}})
        stamp = str(int(time.time()))
        digest = hmac.new(b"whsec_x", f"{stamp}.{body}".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(self.post(body, f"t={stamp},v1={digest}").status_code, 200)
        self.assertEqual(self.post(body, f"t={stamp},v1={'0' * 64}").status_code, 400)


class ClaimLinkAndGateTests(TestCase):
    def setUp(self):
        self.user, self.restaurant, self.venue = owner_with_venue()
        self.org = self.restaurant.organization

    def test_a_public_payment_emails_one_claim_link_that_attaches_it_from_another_browser(self):
        from django.core import mail

        purchase = fulfil.record_checkout_session(session())
        fulfil.record_checkout_session(session())  # the webhook and the return page both fire: one email only
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/billing/claim/", mail.outbox[0].body)
        token = fulfil.claim_token(purchase)
        anonymous = self.client.get(f"/billing/claim/{token}/")
        self.assertRedirects(anonymous, "/signup/", fetch_redirect_response=False)
        other = self.client_class()
        other.force_login(self.user)
        response = other.get(f"/billing/claim/{token}/")
        self.assertRedirects(response, "/app/price-check/", fetch_redirect_response=False)
        self.assertTrue(access.pass_active(self.org))

    def test_a_bad_claim_link_is_refused_kindly(self):
        self.assertRedirects(self.client.get("/billing/claim/not-a-token/"), "/contact/", fetch_redirect_response=False)

    @override_settings(BILLING_ENFORCED=True)
    def test_nothing_that_costs_money_runs_without_a_plan(self):
        from apps.price_check import owner

        with self.assertRaises(owner.Refused):
            owner.start_check(self.restaurant, self.user)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post("/app/price-check/dish/", {"query": "fish sandwich"}).status_code, 402)
        self.assertContains(self.client.get("/app/price-check/"), "Choose a plan")
        fulfil.record_checkout_session(session(self.org))
        self.assertNotContains(self.client.get("/app/price-check/"), "Choose a plan")
