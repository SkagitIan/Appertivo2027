from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from . import calculators as calc


class DeliveryMathTests(SimpleTestCase):
    def test_worked_example_from_the_guide(self):
        r = calc.delivery_breakdown(Decimal("40"), Decimal("20"), Decimal("0"), Decimal("30"), Decimal("1.50"), Decimal("0"))
        self.assertEqual(r["keep"], Decimal("18.50"))
        self.assertEqual(r["dine_in_keep"], Decimal("28.00"))
        self.assertEqual(r["difference"], Decimal("9.50"))

    def test_breakeven_price_restores_dine_in_dollars(self):
        r = calc.delivery_breakdown(Decimal("40"), Decimal("20"), Decimal("3"), Decimal("30"), Decimal("1.50"), Decimal("2"))
        price = r["breakeven_price"]
        kept = price * (1 - Decimal("0.23")) - Decimal("12") - Decimal("1.50") - Decimal("2")
        self.assertAlmostEqual(float(kept), float(r["dine_in_keep"]), places=1)

    def test_breakeven_guide_example(self):
        # $14 dine-in, $0.50 packaging, 20% commission: (14 + 0.5) / 0.8 = 18.125 -> 18.13
        r = calc.delivery_breakdown(Decimal("14"), Decimal("20"), Decimal("0"), Decimal("0"), Decimal("0.50"), Decimal("0"))
        self.assertEqual(r["breakeven_price"], Decimal("18.13"))

    def test_take_rate_of_100_percent_has_no_breakeven(self):
        r = calc.delivery_breakdown(Decimal("40"), Decimal("100"), Decimal("0"), Decimal("30"), Decimal("0"), Decimal("0"))
        self.assertIsNone(r["breakeven_price"])

    def test_parse_decimal(self):
        self.assertEqual(calc.parse_decimal("$1,250.50"), Decimal("1250.50"))
        for bad in ("", "abc", "-1", "NaN", "Infinity", "1e999"):
            with self.assertRaises(ValueError):
                calc.parse_decimal(bad)


class MenuMathTests(SimpleTestCase):
    def test_worked_example_from_the_guide(self):
        plate = calc.plate_cost([("chicken", Decimal("2.40")), ("rice", Decimal("0.20")), ("veg", Decimal("0.45")), ("sauce", Decimal("0.35"))])
        self.assertEqual(plate, Decimal("3.40"))
        r = calc.menu_pricing(plate, Decimal("14"), Decimal("28"))
        self.assertEqual(r["food_cost_pct"], Decimal("24.29"))
        self.assertEqual(r["margin"], Decimal("10.60"))
        self.assertEqual(r["target_price"], Decimal("12.14"))


class FreeToolPageTests(SimpleTestCase):
    def test_index_and_forms_render_without_input(self):
        for path in ("/free-tools/", "/free-tools/delivery-fee-calculator/", "/free-tools/menu-price-calculator/"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_delivery_result(self):
        r = self.client.get("/free-tools/delivery-fee-calculator/", {"subtotal": "40", "commission": "20", "food_cost": "30", "packaging": "1.50"})
        self.assertContains(r, "You keep $18.50")

    def test_delivery_rejects_bad_input(self):
        r = self.client.get("/free-tools/delivery-fee-calculator/", {"subtotal": "abc", "commission": "150"})
        self.assertContains(r, "Enter a valid number.")
        self.assertNotContains(r, "You keep")

    def test_delivery_input_is_escaped(self):
        r = self.client.get("/free-tools/delivery-fee-calculator/", {"subtotal": '"><script>alert(1)</script>'})
        self.assertNotContains(r, "<script>alert(1)</script>")

    def test_menu_price_result(self):
        r = self.client.get("/free-tools/menu-price-calculator/", {"ingredient": ["a", "b"], "cost": ["2.40", "1.00"], "price": "14", "target": "28"})
        self.assertContains(r, "Plate cost: $3.40")
        self.assertContains(r, "24.29%")

    def test_menu_price_needs_an_ingredient(self):
        r = self.client.get("/free-tools/menu-price-calculator/", {"price": "14"})
        self.assertContains(r, "Add at least one ingredient cost.")


class DeliveryProductPageTests(TestCase):
    def test_public_page_is_indexable_and_has_structured_data(self):
        r = self.client.get("/tools/delivery-menu-autopilot/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "<title>Delivery Menu Autopilot")
        self.assertContains(r, 'rel="canonical"')
        self.assertContains(r, "SoftwareApplication")
        self.assertContains(r, "FAQPage")
        self.assertContains(r, "made-up restaurant")  # the example is labeled
        self.assertNotContains(r, 'content="noindex')
        self.assertContains(r, "/static/site/img/delivery-menu-mark.svg")

    def test_page_is_in_the_sitemap_and_linked_from_free_tools(self):
        self.assertContains(self.client.get("/sitemap.xml"), "/tools/delivery-menu-autopilot/")
        self.assertContains(self.client.get("/free-tools/"), "/tools/delivery-menu-autopilot/")


class SpecialsProductPageTests(TestCase):
    def test_public_page_is_indexable_and_has_structured_data(self):
        r = self.client.get("/tools/generate-specials/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "<title>Generate Specials")
        self.assertContains(r, 'rel="canonical"')
        self.assertContains(r, "SoftwareApplication")
        self.assertContains(r, "FAQPage")
        self.assertContains(r, "made-up restaurant")
        self.assertNotContains(r, 'content="noindex')
        self.assertContains(r, "/static/site/img/specials-mark.svg")

    def test_page_is_in_the_sitemap_nav_and_free_tools(self):
        self.assertContains(self.client.get("/sitemap.xml"), "/tools/generate-specials/")
        self.assertContains(self.client.get("/free-tools/"), "/tools/generate-specials/")
        self.assertContains(self.client.get("/"), "/tools/generate-specials/")


class SpecialsPublicGalleryTests(TestCase):
    def setUp(self):
        from apps.workspace.tests import make_owner

        _, self.restaurant = make_owner("g@example.com", "Casa Uno")

    def _make(self, name, status="ready", dismissed=False, text="Nice."):
        from apps.specials.models import SpecialRequest

        return SpecialRequest.objects.create(
            restaurant=self.restaurant, ingredients="", input_hash=name, status="complete", image=b"\xff\xd8jpg" if status == "ready" else None, image_status=status,
            dismissed=dismissed, ideas=[{"name": name, "description": text, "price": "12.00", "uses": [], "tags": []}])

    def test_gallery_shows_only_eligible_specials_without_the_restaurant(self):
        shown, hidden, gone, leaky, nophoto = (self._make("Tomato Bisque"), self._make("Hidden Soup", dismissed=True), self._make("Deleted"),
                                               self._make("Casa Uno Special"), self._make("No Photo", status="failed"))
        r = self.client.get("/tools/generate-specials/")
        self.assertContains(r, "Tomato Bisque")
        self.assertContains(r, f"/tools/generate-specials/photo/{shown.pk}.jpg")
        for text in ("Hidden Soup", "Casa Uno", "No Photo"):
            self.assertNotContains(r, text)
        self.assertEqual(self.client.get(f"/tools/generate-specials/photo/{shown.pk}.jpg")["Content-Type"], "image/jpeg")
        for bad in (hidden, leaky, nophoto):
            self.assertEqual(self.client.get(f"/tools/generate-specials/photo/{bad.pk}.jpg").status_code, 404)

    def test_repeated_names_show_once_and_empty_gallery_is_hidden(self):
        self.assertNotContains(self.client.get("/tools/generate-specials/"), "Fresh from other kitchens")
        self._make("Same Dish")
        self._make("Same Dish")
        self.assertContains(self.client.get("/tools/generate-specials/"), "Same Dish", count=2)  # card title + image alt, once each
