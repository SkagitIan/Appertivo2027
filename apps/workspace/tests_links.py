from django.test import TestCase, override_settings

from apps.workspace.models import LinkClick, TrackedLink
from apps.workspace.tests import make_owner


@override_settings(SITE_URL="https://appertivo.example")
class TrackLinksTests(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("a@example.com", "Casa Uno")
        self.client.force_login(self.user)

    def create(self, name="Spring flyer", url="https://casauno.example/menu"):
        return self.client.post("/app/links/", {"name": name, "destination_url": url})

    def test_create_link_and_list_it(self):
        self.assertRedirects(self.create(), "/app/links/", fetch_redirect_response=False)
        link = TrackedLink.objects.get()
        self.assertEqual(link.organization, self.restaurant.organization)
        self.assertEqual(len(link.code), 7)
        self.assertContains(self.client.get("/app/links/"), f"https://appertivo.example/l/{link.code}/")

    def test_rejects_non_web_and_own_domain_destinations(self):
        for bad in ("javascript:alert(1)", "ftp://x.example/a", "https://appertivo.example/login/"):
            response = self.create(url=bad)
            self.assertEqual(response.status_code, 200, bad)
        self.assertEqual(TrackedLink.objects.count(), 0)

    def test_bare_domain_gets_https(self):
        self.create(url="casauno.example/menu")
        self.assertEqual(TrackedLink.objects.get().destination_url, "https://casauno.example/menu")

    def test_follow_redirects_and_counts_without_visitor_data(self):
        self.create()
        link = TrackedLink.objects.get()
        anon = self.client_class()
        response = anon.get(f"/l/{link.code}/?src=Flyer", HTTP_USER_AGENT="secret-agent", REMOTE_ADDR="203.0.113.9")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://casauno.example/menu")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        click = LinkClick.objects.get()
        self.assertEqual(click.source, "flyer")
        self.assertEqual({f.name for f in LinkClick._meta.get_fields()}, {"id", "link", "clicked_at", "source"})

    def test_bad_source_label_is_dropped_and_head_is_not_counted(self):
        self.create()
        link = TrackedLink.objects.get()
        self.client.get(f"/l/{link.code}/?src=<script>")
        self.assertEqual(LinkClick.objects.get().source, "")
        self.client.head(f"/l/{link.code}/")
        self.assertEqual(LinkClick.objects.count(), 1)

    def test_turned_off_link_shows_notice_and_is_not_counted(self):
        self.create()
        link = TrackedLink.objects.get()
        self.client.post(f"/app/links/{link.pk}/toggle/")
        response = self.client.get(f"/l/{link.code}/")
        self.assertEqual(response.status_code, 410)
        self.assertContains(response, "This link is turned off.", status_code=410)
        self.assertEqual(LinkClick.objects.count(), 0)

    def test_unknown_code_is_404(self):
        self.assertEqual(self.client.get("/l/nope123/").status_code, 404)

    def test_other_organizations_links_are_unreachable(self):
        other_user, other_restaurant = make_owner("b@example.com", "Other Place")
        theirs = TrackedLink.objects.create(organization=other_restaurant.organization, name="Theirs", destination_url="https://x.example", code="zzzzzzz")
        self.assertEqual(self.client.get(f"/app/links/{theirs.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"/app/links/{theirs.pk}/toggle/").status_code, 404)
        self.assertNotContains(self.client.get("/app/links/"), "Theirs")

    def test_detail_shows_counts_by_source(self):
        self.create()
        link = TrackedLink.objects.get()
        for src in ("flyer", "flyer", "instagram", ""):
            self.client.get(f"/l/{link.code}/", {"src": src})
        page = self.client.get(f"/app/links/{link.pk}/")
        self.assertContains(page, "flyer: 2")
        self.assertContains(page, "No source label: 1")
        self.assertContains(page, "<b>4</b><span>Visits, all time</span>")

    def test_active_link_limit(self):
        organization = self.restaurant.organization
        TrackedLink.objects.bulk_create([TrackedLink(organization=organization, name=f"l{i}", destination_url="https://x.example", code=f"c{i:06d}") for i in range(100)])
        response = self.create()
        self.assertContains(response, "up to 100 active links")
        self.assertEqual(TrackedLink.objects.count(), 100)

    def test_overview_lists_links_as_available(self):
        self.assertContains(self.client.get("/app/"), "/app/links/")


    def test_detail_has_qr_trend_and_source_variants(self):
        self.create()
        link = TrackedLink.objects.get()
        self.client.get(f"/l/{link.code}/", {"src": "flyer"})
        page = self.client.get(f"/app/links/{link.pk}/")
        self.assertContains(page, "<svg")
        self.assertContains(page, f"/l/{link.code}/?src=receipt")
        self.assertContains(page, "Last 14 days")
        qr = self.client.get(f"/app/links/{link.pk}/qr.svg")
        self.assertEqual(qr["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", qr.content)

    def test_other_organizations_cannot_get_a_qr_code(self):
        self.create()
        link = TrackedLink.objects.get()
        stranger, _ = make_owner("s@example.com", "Other")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(f"/app/links/{link.pk}/qr.svg").status_code, 404)
