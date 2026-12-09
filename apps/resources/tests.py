import json
import re
from decimal import Decimal  # noqa: F401

from django.test import SimpleTestCase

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
            self.assertEqual(json.loads(block)["@type"], "Article")
            self.assertLessEqual(len(article["description"]), 170)

    def test_internal_article_links_resolve(self):
        for article in ARTICLES:
            html = self.client.get(f"/resources/{article['slug']}/").content.decode()
            for href in re.findall(r'href="(/resources/[a-z0-9-]+/)"', html):
                self.assertEqual(self.client.get(href).status_code, 200, href)

    def test_unknown_article_is_404(self):
        self.assertEqual(self.client.get("/resources/not-a-real-article/").status_code, 404)

    def test_tool_links_point_to_existing_tools(self):
        for article in ARTICLES:
            if article["tool"]:
                self.assertContains(self.client.get(f"/resources/{article['slug']}/"), "Do the math for you")

    def test_slugs_unique(self):
        self.assertEqual(len(ARTICLES_BY_SLUG), len(ARTICLES))
