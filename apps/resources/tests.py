import json
import re
from decimal import Decimal  # noqa: F401

from django.test import SimpleTestCase, TestCase

from .content import ARTICLES, ARTICLES_BY_SLUG


class ResourceCenterTests(SimpleTestCase):
    def test_index_lists_every_article(self):
        response = self.client.get("/resources/")
        self.assertEqual(response.status_code, 200)
        for article in ARTICLES:
            self.assertContains(response, f'/resources/{article["slug"]}/')

    def test_every_article_renders_with_metadata(self):
        for article in ARTICLES:
            response = self.client.get(f"/resources/{article['slug']}/")
            self.assertEqual(response.status_code, 200, article["slug"])
            html = response.content.decode()
            self.assertIn(f"<title>{article['title']} | Appertivo</title>", html.replace("&amp;", "&"))
            self.assertEqual(html.count("<h1>"), 1, article["slug"])
            block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
            graph = json.loads(block)
            self.assertEqual({node["@type"] for node in graph["@graph"]}, {"Article", "BreadcrumbList"})
            self.assertIn(f"/static/site/img/guides/{article['slug']}.svg", html)
            self.assertLessEqual(len(article["description"]), 170)

    def test_internal_article_links_resolve(self):
        for article in ARTICLES:
            html = self.client.get(f"/resources/{article['slug']}/").content.decode()
            for href in re.findall(r'href="(/resources/[a-z0-9-]+/)"', html):
                self.assertEqual(self.client.get(href).status_code, 200, href)

    def test_unknown_article_is_404(self):
        self.assertEqual(self.client.get("/resources/not-a-real-article/").status_code, 404)

    def test_guides_offer_only_pricegap(self):
        for article in ARTICLES:
            page = self.client.get(f"/resources/{article['slug']}/")
            self.assertContains(page, "/tools/restaurant-competitive-analysis/")
            for retired in ("/free-tools/", "/app/specials/", "Track Links", "Generate Specials"):
                self.assertNotContains(page, retired)

    def test_slugs_unique(self):
        self.assertEqual(len(ARTICLES_BY_SLUG), len(ARTICLES))


class TagTests(TestCase):
    def test_tag_filter_and_product_pages_show_their_guides(self):
        index = self.client.get("/resources/?tag=specials")
        self.assertContains(index, "Why daily specials matter")
        self.assertNotContains(index, "Prime cost: the one number")
        self.assertContains(self.client.get("/tools/generate-specials/"), "Guides on running specials")
        self.assertContains(self.client.get("/tools/generate-specials/"), "/resources/why-daily-specials-matter/")
        delivery = self.client.get("/tools/delivery-menu-autopilot/")
        self.assertContains(delivery, "/resources/delivery-app-fees/")
        self.assertNotContains(delivery, "/resources/why-daily-specials-matter/")

    def test_new_specials_articles_render_and_link_to_the_tool(self):
        for slug in ("why-daily-specials-matter", "turn-surplus-into-specials", "name-and-describe-a-special", "run-and-review-specials"):
            r = self.client.get(f"/resources/{slug}/")
            self.assertNotContains(r, "/tools/generate-specials/")  # that tool is hidden while Appertivo is the one product
            self.assertContains(r, "?tag=specials")
        self.assertContains(self.client.get("/sitemap.xml"), "/resources/why-daily-specials-matter/")

    def test_home_links_to_comparison_and_contact(self):
        home = self.client.get("/")
        for href in ("/tools/restaurant-competitive-analysis/", "/contact/"):
            self.assertContains(home, href)
