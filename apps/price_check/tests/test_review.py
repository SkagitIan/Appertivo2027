from django.utils import timezone
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.market_data.models import CompetitorChoice, CrawlSnapshot, Venue
from apps.price_check import llm_match, services
from apps.price_check.models import PriceMatch
from .test_owner import menu_for, owner_with_venue


@override_settings(PRICE_CHECK_REPORT_CACHE_SECONDS=600)
class ReviewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user, self.restaurant, self.venue = owner_with_venue(name="cob + cork")
        self.client.force_login(self.user)
        self.menu = menu_for(self.venue, [("Oven Fries", "8"), ("Oven Fries", "10")])
        self.menu.items.update(category="Sides")
        rival = Venue.objects.create(google_place_id="nearby", name="Neighbor")
        menu_for(rival, [("Fries", "9"), ("Truffle fries", "30")])
        CompetitorChoice.objects.create(restaurant=self.restaurant, venue=rival, choice="include")
        self.match = PriceMatch.objects.create(restaurant=self.restaurant, status="complete",
            input_hash=llm_match.input_hash(self.restaurant),
            answer={"dishes": [{"owner_row": "S.1", "matches": [{"row": "V1.1", "match": "similar"}]}]},
            second_answer={"dishes": [{"owner_row": "S.2", "matches": [{"row": "V1.2", "match": "similar"}]}]})
        self.url = reverse("app-pricecheck-review", args=[self.match.pk])
        self.payload = {"owner": "S.1", "row": "V1.1", "action": "approve"}

    def test_approval_changes_cached_median_and_undo_restores(self):
        page = self.client.get(reverse("app-pricecheck"))
        self.assertContains(page, "Include this price")
        self.assertFalse(page.context["rows"])
        page = self.client.post(self.url, self.payload, follow=True)
        self.assertEqual([(r["price"], r["reference_price"], r["median"], r["status_key"]) for r in page.context["rows"]], [(8, 9, None, "directional")])
        self.assertContains(page, "Observed reference")
        page = self.client.post(self.url, {**self.payload, "action": "undo"}, follow=True)
        self.assertFalse(page.context["rows"])

    def test_stale_foreign_and_out_of_range_pairs_refused(self):
        self.client.post(self.url, {**self.payload, "owner": "S.2", "row": "V1.2"})
        other, _, _ = owner_with_venue("another@example.com", place_id="other")
        self.client.force_login(other)
        self.client.post(self.url, self.payload)
        self.client.force_login(self.user)
        self.menu.items.update(price_text="changed")
        self.client.post(self.url, self.payload)
        self.match.refresh_from_db()
        self.assertEqual(self.match.approved, {})

    def test_staff_audit_shows_pdf_and_pending(self):
        url = reverse("price-check-detail", args=[self.restaurant.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.user.is_staff = True
        self.user.save()
        self.venue.website = "https://www.cobandcork.com/"
        self.venue.save()
        crawl = CrawlSnapshot.objects.create(venue=self.venue, status="completed")
        pdf = self.venue.website + "_files/ugd/dinner.pdf"
        crawl.pages.create(venue=self.venue, url=self.venue.website + "menu", title="Menu", fetched_at=timezone.now(), links=[pdf])
        self.menu.images_used = [pdf + "#page=1"]
        self.menu.save()
        self.menu.items.update(source_url=pdf + "#page=1")
        page = self.client.get(url)
        self.assertContains(page, "2 items attributed")
        self.assertContains(page, "1 possible only")
        self.assertContains(page, "Outside price range")
        self.assertEqual(len(services.comparison(self.restaurant)["result"]["dishes"]), 2)

    def test_non_main_sections_survive_even_without_model(self):
        self.match.delete()
        rival = Venue.objects.get(google_place_id="nearby").menus.first()
        for section, name in [("Appetizers", "Warm Biscuits"), ("Sides", "Honey Brussels"), ("Desserts", "Apple Pie")]:
            self.menu.items.create(category=section, name=name, price_min=8)
            rival.items.create(category=section, name=name, price_min=9)
        rival.items.create(category="Entrees", name="Honey Brussels", price_min=14)
        dishes = services.comparison(self.restaurant)["result"]["dishes"]
        self.assertEqual([d["median"] for d in dishes if d["status"] == "compared"], [9, 9, 9])

    def test_owner_rematches_saved_menu_without_full_scan(self):
        from unittest.mock import patch

        self.match.input_hash = llm_match.input_hash(self.restaurant, version="price_match_v2")
        self.match.save()
        self.assertNotContains(self.client.get(reverse("app-pricecheck")), "Match all sections")
        url = reverse("app-pricecheck-rematch")
        with patch("apps.price_check.tasks.run_match_job.defer") as queue:
            self.client.post(url, {"restaurant": 99999})
            self.client.post(url)
            new = self.restaurant.price_matches.get(status="pending")
            queue.assert_called_once_with(match_id=new.pk)
            self.assertEqual(new.input_hash, llm_match.input_hash(self.restaurant))
            self.assertEqual(new.created_by, self.user)

    def test_old_pass_is_readable_but_not_reused_by_new_scans(self):
        self.match.input_hash = llm_match.input_hash(self.restaurant, version="price_match_v2")
        self.match.save()
        self.assertTrue(services.comparison(self.restaurant)["matching"]["legacy"])
        self.assertEqual(llm_match.plan(self.restaurant)["calls"], 2)


class MixedDocumentTests(TestCase):
    def test_image_page_after_long_text_page_reaches_vision(self):
        import io
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
        from apps.market_data.services.menu_upload import _pdf_pages
        from apps.market_data.tests.test_menu_upload import PDF_IMAGE_ONLY

        writer = PdfWriter()
        page = writer.add_blank_page(612, 792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 50 740 Td " + b"(Dublin Smash Burger 18) Tj 0 -16 Td " * 15 + b"ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        writer.append(io.BytesIO(PDF_IMAGE_ONLY))
        buffer = io.BytesIO()
        writer.write(buffer)
        pages, images, warnings = _pdf_pages(buffer.getvalue(), "mixed", 8)
        self.assertEqual([p["url"] for p in pages], ["mixed page 1"])
        self.assertEqual([i[0] for i in images], ["mixed page 2"])
        self.assertFalse(warnings)


class AuditRegressionTests(TestCase):
    def test_shared_beef_is_not_enough(self):
        from apps.price_check.review import extend_fallback
        from apps.market_data.models import MenuItem

        a, b = Venue(pk=1, name="Owner"), Venue(pk=2, name="Nearby")
        mine = MenuItem(name="Corned Beef Benedict", price_min=22)
        peer = MenuItem(name="Steak & Eggs", price_min=32)
        data = {"dishes": [{"name": mine.name, "price": 22, "matches": [
            {"venue": b.name, "name": peer.name, "price": 32, "strength": "strong"}]}]}
        result = extend_fallback(None, [("S.1", a, mine), ("V1.1", b, peer)], data)
        self.assertEqual(result["compared"], 0)

    def test_add_on_is_not_the_base_price(self):
        from decimal import Decimal
        from apps.market_data.models import MenuItem

        item = MenuItem(price_min=Decimal("5.79"), price_text="$15.59; Add 2 eggs for $5.79.")
        self.assertEqual(services.base_price(item), Decimal("15.59"))
        item.price_text = "$5.79 / $15.59"
        self.assertEqual(services.base_price(item), Decimal("5.79"))

    def test_price_hint_never_overwrites_menu(self):
        from apps.price_check.audit import nearby_price
        from apps.market_data.models import MenuItem

        item = MenuItem(name="Corned Beef Hash", source_url="https://menu.example/")
        pages = {item.source_url: "Corned Beef Hash*\nEggs and potatoes\n\n$18.99\n"}
        self.assertEqual(nearby_price(item, pages), "$18.99")
        self.assertIsNone(item.price_min)
        self.assertEqual(nearby_price(item, {}), "")
