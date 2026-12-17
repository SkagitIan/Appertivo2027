import json
import re

from django.test import SimpleTestCase, override_settings

from apps.resources.content import ARTICLES


@override_settings(SITE_URL="https://appertivo.example")
class SeoTests(SimpleTestCase):
    def test_home_has_canonical_og_and_jsonld(self):
        html = self.client.get("/").content.decode()
        self.assertIn('<link rel="canonical" href="https://appertivo.example/">', html)
        self.assertIn("<title>Compare Your Menu Prices to Nearby Restaurants | PriceGap</title>", html)
        self.assertIn('property="og:title"', html)
        self.assertIn('name="twitter:card"', html)
        block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
        data = json.loads(block)
        types = {node["@type"] for node in data["@graph"]}
        self.assertEqual(types, {"Organization", "WebSite", "SoftwareApplication", "FAQPage"})

    def test_home_faq_markup_matches_visible_questions(self):
        html = self.client.get("/").content.decode()
        block = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
        faq = [n for n in block["@graph"] if n["@type"] == "FAQPage"][0]
        for question in faq["mainEntity"]:
            self.assertIn(question["name"], html.split("</script>", 1)[1])

    def test_auth_pages_are_noindex(self):
        for path in ("/login/", "/signup/", "/password-reset/"):
            self.assertContains(self.client.get(path), 'content="noindex,follow"')

    def test_nonproduction_host_gets_noindex_header(self):
        with override_settings(PUBLIC_INDEX_HOSTS={"appertivo.com", "www.appertivo.com"}, ALLOWED_HOSTS=["*"]):
            response = self.client.get("/", HTTP_HOST="web-development.example")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_public_host_does_not_get_noindex_header(self):
        with override_settings(PUBLIC_INDEX_HOSTS={"appertivo.com", "www.appertivo.com"}, ALLOWED_HOSTS=["*"]):
            response = self.client.get("/", HTTP_HOST="appertivo.com")
        self.assertIsNone(response.get("X-Robots-Tag"))

    def test_robots_txt(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response["Content-Type"], "text/plain")
        body = response.content.decode()
        self.assertIn("Disallow: /app/", body)
        self.assertIn("Sitemap: https://appertivo.example/sitemap.xml", body)

    def test_sitemap_lists_public_pages_only(self):
        body = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("https://appertivo.example/</loc>", body)
        self.assertIn("https://appertivo.example/resources/", body)
        self.assertIn("https://appertivo.example/tools/restaurant-competitive-analysis/", body)
        for article in ARTICLES:
            self.assertIn(f"/resources/{article['slug']}/</loc>", body)
        for private in ("/app/", "/login/", "/admin/", "/staff/"):
            self.assertNotIn(f"appertivo.example{private}", body)

    def test_canonical_ignores_host_header(self):
        with override_settings(ALLOWED_HOSTS=["*"]):
            html = self.client.get("/", HTTP_HOST="evil.test").content.decode()
        self.assertNotIn("evil.test", html)
