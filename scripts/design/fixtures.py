"""Render synthetic HTML for local browser QA only, with Django's disposable test database."""
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User, OrganizationMembership
from apps.billing.models import BillingAccount
from apps.price_check.owner import _row
from apps.price_check.tests.test_owner import owner_with_venue
from apps.prompt_lab.models import LabRun
from apps.prospects import build, send
from apps.prospects.tests.test_prospects import ROWS, venue, menu
from apps.workspace.models import TrackedLink
from apps.workspace.navigation import nav_context
from apps.workspace.tests_scorecard import data, item, venue_data, scorecard


def example_rows():
    for i, (name, price, median) in enumerate([
        ("Smoked brisket sandwich", 16, 19), ("Wild salmon", 29, 26), ("House burger", 18, 18),
        ("Truffle fries", 9, 11), ("Roasted beet salad", 14, 14), ("Clam chowder", 12, 10),
        ("Lemon tart", 8, 8), ("Chicken club", 15, 17),
    ]):
        offsets = [-1, 1] if i == 3 else [-2, 0, 2]
        dish = dict(name=name, price=Decimal(price), median=Decimal(median),
                    low=Decimal(median + min(offsets)), high=Decimal(median + max(offsets)),
                    position="below" if price < median else "above" if price > median else "in_line",
                    matches=[dict(venue=v, price=Decimal(median+j), name=name, strength="exact")
                             for v, j in zip(["Harbor Grill", "River House", "Pine Cafe"], offsets)])
        yield dict(_row(dish, None, {}), watched=i == 2)


@override_settings(STAFF_ONLY_TOOLS=True, BILLING_ENFORCED=False, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class Screens(TestCase):
    def save(self, name, html):
        (self.out / (name + ".html")).write_text(html)

    def page(self, path, name=None, status=200):
        response = self.client.get(path)
        self.assertEqual(response.status_code, status, path)
        self.save(name or path.strip("/").replace("/", "-") or "home", response.content.decode())
        return response.wsgi_request

    @patch("requests.Session.request", side_effect=AssertionError("External HTTP disabled"))
    def test_render(self, _http):
        self.out = Path(os.environ["DESIGN_SNAPSHOT_DIR"])
        self.out.mkdir(mode=0o700, parents=True, exist_ok=True)
        for path in ("/ /about/ /terms/ /privacy/ /contact/ /login/ /signup/ /password-reset/ "
                     "/password-reset/sent/ /password-reset/done/ /password-reset/x/invalid/ /offline/ "
                     "/resources/ /tools/restaurant-competitive-analysis/").split():
            self.page(path)
        for f in (settings.BASE_DIR / "templates/resources/articles").glob("*.html"):
            self.page("/resources/" + f.stem + "/")
        self.page("/resources/?tag=menu", "resources-filter")
        self.page("/unsubscribe/invalid/", "unsubscribe")
        for code in [400, 403, 404, 500]:
            self.save(str(code), render_to_string(f"{code}.html"))
        self.save("receipt", render_to_string("billing/done.html", {"purchase": {"plan": "monthly"}}))
        for f in (settings.BASE_DIR / "templates/emails").glob("[!_]*.html"):
            self.save("email-" + f.stem, render_to_string("emails/" + f.name, dict(
                restaurant_name="Juniper Kitchen", app_url="https://example.com/app/", first_name="Alex",
                restaurant="Juniper Kitchen", plan="Monitoring", line="Your comparison is ready.",
                note=dict(name="Alex Park", email="owner@example.com", message="How can I update my menu?"),
                **{key+"_url": "https://example.com/"+key for key in
                   ("reset", "site", "admin", "unsubscribe", "onboarding", "claim", "subscription")})))
        self.client.force_login(User.objects.create_user(username="new"))
        self.page("/app/onboarding/")
        user, restaurant, subject = owner_with_venue(name="Juniper Kitchen")
        self.client.force_login(user)
        for path in "price-check price-check/watchlist neighborhood opportunities restaurant menu subscription settings".split():
            self.page("/app/" + path + "/")
        with self.settings(BILLING_ENFORCED=True):
            self.page("/app/neighborhood/", "neighborhood-locked")
            self.page("/app/opportunities/", "opportunities-locked")
            account = BillingAccount.objects.create(organization=restaurant.organization, access_until=timezone.now()+timedelta(days=7))
            self.page("/app/subscription/", "pass")
            account.monitoring_status = "active"
            account.stripe_customer_id = "cus_example"
            account.access_until = None
            account.save()
            self.page("/app/subscription/", "monitoring")
            account.monitoring_status = "canceled"
            account.save()
            self.page("/app/subscription/", "lapsed")
        report = dict(runs_left=3, rows=list(example_rows()), has_results=True, has_access=True, below=3,
                      above=2, inline=3, as_of=True, as_of_date=timezone.now(),
                      wow_line=dict(text="Your brisket sandwich is $3 below the local median."))
        with patch("apps.price_check.owner.report", side_effect=lambda *args: report.copy()), patch("apps.price_check.owner_views.signals.prepare"):
            self.page("/app/price-check/", "prices")
            self.page("/app/price-check/watchlist/", "watch")
            scan = dict(center=dict(lat=48.4, lng=-122.3), places=[dict(name="Pine Cafe", lat=48.402,
                        lng=-122.302, ready=True)], menus=1, prices=16, dishes=["House burger"])
            for key, values in dict(scan=dict(running=True, progress=scan), empty=dict(run=True, own_prices=0),
                                    plan=dict(has_access=False), frozen=dict(has_results=True, has_access=False),
                                    failed=dict(run=True, matching={"state": "failed"}), start={}).items():
                report.update(has_results=False, running=False, run=None, has_access=True, matching={})
                report.update(values)
                self.page("/app/price-check/", "state-" + key)
        staff = User.objects.create_superuser(username="staff", email="staff@example.com", password="example", display_name="Alex Park")
        OrganizationMembership.objects.create(user=staff, organization=restaurant.organization, role="owner")
        self.client.force_login(staff)
        request = self.page("/app/", "dashboard")
        self.page("/design-system/", "system")
        for path in ("/admin/ /admin/menu_analysis/ingredient/ /admin/operations/ /admin/menu_analysis/ingredient/overview/ "
                     "/admin/review_analysis/reviewanalysisrun/add/ /staff/ /staff/price-check/ /staff/prospects/ "
                     "/staff/content/ /staff/lab/ /staff/lab/new/ /tools/delivery-menu-autopilot/ /tools/generate-specials/ "
                     "/app/competitive-analysis/ /app/specials/ /app/specials/saved/ /app/links/ /app/delivery/ "
                     "/app/tools/menu/ /app/tools/pricewatcher/").split():
            self.page(path)
        self.page(f"/staff/customers/{restaurant.pk}/", "staff-customers-1")
        self.page(f"/staff/price-check/{restaurant.pk}/", "staff-price-check-1")
        link = TrackedLink.objects.create(code="sample", organization=restaurant.organization, is_active=False,
                                          name="Winter menu", destination_url="https://example.com", created_by=user)
        self.page(f"/app/links/{link.pk}/", "link-detail")
        self.page("/l/sample/", "link-off", 410)
        a, b = [LabRun.objects.create(label=label, instruction=label) for label in ("Menu", "Price")]
        self.page(f"/staff/lab/{a.pk}/", "lab-detail")
        self.page(f"/staff/lab/compare/?a={a.pk}&b={b.pk}", "lab-compare")
        v = venue()
        menu(v)
        with patch.object(build, "comparison", return_value=(ROWS, 6)):
            prospect = build.build(v)
        self.page(f"/staff/prospects/{prospect.pk}/", "prospect")
        prospect.status = "sent"
        prospect.selected = ["Ribeye", "Fish Tacos"]
        prospect.save()
        self.page(f"/p/{prospect.slug}/", "preview")
        self.page(urlsplit(send.unsubscribe_url(prospect)).path, "prospect-unsubscribe")
        card = scorecard.build(data([venue_data(name, you=i == 0, menu=[item("Ribeye", 30+i), item("Salmon", 22-i)])
                                     for i, name in enumerate(["Juniper Kitchen", "Harbor Grill", "River House"])]))
        card["run"] = {"pk": 1}
        wow = [dict(headline="Two nearby menus list salmon", subtitle="Compare portions", details="Review sides and sizes.",
                    next_step="Check your menu.", sources=2, confidence="medium")]
        ctx = dict(card=card, wow=wow, no_thumbs=True, restaurant_name=restaurant.name, **nav_context("competitive", staff))
        self.save("scorecard", render_to_string("workspace/competitive.html", ctx, request))
        self.save("progress", render_to_string("workspace/competitive_progress.html", ctx, request))
        with patch("apps.workspace.sample_report.build_sample", return_value=(card, wow, {}, [])):
            self.page("/sample-report/")
