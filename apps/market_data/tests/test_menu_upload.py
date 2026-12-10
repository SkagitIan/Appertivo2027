"""Owner menu upload: validation, reading PDFs/photos/text through a fake gateway, and the page flow. No provider is called."""
import io
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from apps.market_data.models import AcquisitionRun, ExtractedMenu, MenuItem, MenuUpload, Venue
from apps.market_data.services import menu_upload as mu, runner
from apps.workspace.tests import make_owner

PNG = io.BytesIO()
Image.new("RGB", (40, 40), "white").save(PNG, format="PNG")
PNG = PNG.getvalue()
PDF_IMAGE_ONLY = io.BytesIO()
Image.new("RGB", (200, 200), "white").save(PDF_IMAGE_ONLY, format="PDF")
PDF_IMAGE_ONLY = PDF_IMAGE_ONLY.getvalue()


class FakeGateway:
    def __init__(self, items=("Burger",)):
        self.calls, self.items = [], items

    def generate(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs.get("images")))
        return {"request_id": f"r{len(self.calls)}", "model": "m", "provider": "openai",
                "structured_output": {"status": "complete", "coverage_notes": [], "items": [{"name": n, "category": "Mains", "description": "", "price_text": "$16", "price_min": 16, "price_max": 16} for n in self.items]}}


def make_run(restaurant, user):
    subject = Venue.objects.create(google_place_id="p-us", name="Stevie's", city="San Jose")
    restaurant.venue = subject
    restaurant.save()
    return AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, initiated_by=user,
                                         owner_review=True, confirmed_at=timezone.now(), status=AcquisitionRun.Status.COMPLETE, report_stage="needs_menu")


class Base(TestCase):
    def setUp(self):
        self.user, self.restaurant = make_owner("owner@example.com", "Stevie's")
        self.run = make_run(self.restaurant, self.user)

    def upload(self, name, data):
        return SimpleUploadedFile(name, data)


class ValidationTests(Base):
    def test_files_are_checked_by_content_not_name(self):
        self.assertEqual(mu.sniff("x.pdf", PNG)[0], "image")
        self.assertEqual(mu.sniff("menu.png", b"%PDF-1.4 ..."), ("pdf", "application/pdf"))
        self.assertEqual(mu.sniff("notes.txt", b"Burger 16")[0], "text")
        self.assertEqual(mu.sniff("menu.docx", b"PK\x03\x04")[0], "")
        self.assertEqual(mu.sniff("evil.png", b"MZ\x90")[0], "")

    def test_rejects_unreadable_types_too_many_files_empty_and_big_files(self):
        with self.assertRaisesMessage(mu.UploadProblem, "Word or Google doc"):
            mu.save_uploads(self.run, [self.upload("menu.docx", b"PK\x03\x04")])
        with self.assertRaises(mu.UploadProblem):
            mu.save_uploads(self.run, [], "  ")
        with self.assertRaisesMessage(mu.UploadProblem, "at most"):
            mu.save_uploads(self.run, [self.upload(f"{n}.png", PNG) for n in range(9)])
        with override_settings(MARKET_DATA={"MENU_UPLOAD_MAX_BYTES": 10}), self.assertRaisesMessage(mu.UploadProblem, "larger than"):
            mu.save_uploads(self.run, [self.upload("a.png", PNG)])
        self.assertEqual(MenuUpload.objects.count(), 0)

    def test_submit_rounds_per_run_are_capped(self):
        for _ in range(3):
            mu.save_uploads(self.run, [self.upload("a.png", PNG)])
        with self.assertRaisesMessage(mu.UploadProblem, "Continue without"):
            mu.save_uploads(self.run, [self.upload("a.png", PNG)])


class ReadingTests(Base):
    def test_photo_and_pasted_text_become_an_owner_menu_and_the_bytes_are_cleared(self):
        mu.save_uploads(self.run, [self.upload("menu.png", PNG)], "Wings 12.50")
        gateway = FakeGateway(items=("Burger", "Wings"))
        menu = mu.process_uploads(self.run, gateway=gateway)
        self.assertEqual((menu.origin, menu.status), ("owner", ExtractedMenu.Status.COMPLETE))
        self.assertEqual(MenuItem.objects.filter(menu=menu).count(), 2)  # text and image reads both found the same two dishes: kept once
        self.assertEqual(len(gateway.calls), 2)
        self.assertTrue(all(u.status == "processed" and bytes(u.data) == b"" for u in MenuUpload.objects.all()))

    def test_scanned_pdf_is_rendered_to_page_images(self):
        mu.save_uploads(self.run, [self.upload("scan.pdf", PDF_IMAGE_ONLY)])
        gateway = FakeGateway()
        menu = mu.process_uploads(self.run, gateway=gateway)
        self.assertEqual(menu.origin, "owner")
        self.assertEqual(len(gateway.calls), 1)
        self.assertEqual(gateway.calls[0][1][0][0], "image/png")

    def test_identical_upload_is_not_read_twice(self):
        for _ in range(2):
            mu.save_uploads(self.run, [self.upload("menu.png", PNG)])
        gateway = FakeGateway()
        first = mu.process_uploads(self.run, gateway=gateway)
        again = mu.process_uploads(self.run, gateway=gateway)
        self.assertIsNone(again) if not self.run.menu_uploads.filter(status="pending").exists() else None
        self.assertEqual(len(gateway.calls), 1)
        self.assertIsNotNone(first)

    def test_nothing_readable_marks_the_upload_failed_with_a_reason(self):
        mu.save_uploads(self.run, [self.upload("menu.png", PNG)])
        self.assertIsNone(mu.process_uploads(self.run, gateway=FakeGateway(items=())))
        failed = MenuUpload.objects.get()
        self.assertEqual(failed.status, "failed")
        self.assertIn("clearer photo", failed.error)

    def test_owner_menu_wins_over_a_newer_website_menu(self):
        mu.save_uploads(self.run, [self.upload("menu.png", PNG)])
        owner = mu.process_uploads(self.run, gateway=FakeGateway())
        ExtractedMenu.objects.create(venue=self.run.subject, input_hash="w", status=ExtractedMenu.Status.COMPLETE)
        self.assertEqual(ExtractedMenu.current_for(self.run.subject), owner)

    def test_weak_menu_rule(self):
        venue = self.run.subject
        self.assertTrue(mu.menu_is_weak(venue))
        menu = ExtractedMenu.objects.create(venue=venue, input_hash="h", status=ExtractedMenu.Status.PARTIAL)
        MenuItem.objects.bulk_create([MenuItem(menu=menu, name=f"d{n}") for n in range(40)])
        self.assertTrue(mu.menu_is_weak(venue))  # partial
        menu.status = ExtractedMenu.Status.COMPLETE
        menu.save()
        self.assertFalse(mu.menu_is_weak(venue))
        menu.items.filter(name__in=[f"d{n}" for n in range(35)]).delete()
        self.assertTrue(mu.menu_is_weak(venue))  # complete but only 5 items


class PageFlowTests(Base):
    def post(self, **data):
        self.client.force_login(self.user)
        return self.client.post("/app/competitive-analysis/menu/", data, follow=True)

    @override_settings(MARKET_DATA={**settings.MARKET_DATA, "DISPATCH": "inline"})
    def test_owner_uploads_the_menu_and_the_chain_is_queued_after_it_is_read(self):
        with mock.patch.object(mu, "AIGateway", return_value=FakeGateway()), mock.patch("procrastinate.contrib.django.app.configure_task"), \
                self.captureOnCommitCallbacks(execute=True):
            self.post(menu_files=self.upload("menu.png", PNG))
        self.run.refresh_from_db()
        self.assertEqual(self.run.report_stage, "queued")
        self.assertTrue(ExtractedMenu.objects.filter(venue=self.run.subject, origin="owner").exists())

    def test_page_shows_the_ask_and_skip_queues_the_chain(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get("/app/competitive-analysis/"), "couldn't read a full menu")
        with mock.patch("procrastinate.contrib.django.app.configure_task"), self.captureOnCommitCallbacks(execute=True):
            self.client.post("/app/competitive-analysis/menu/skip/")
        self.run.refresh_from_db()
        self.assertEqual(self.run.report_stage, "queued")

    def test_bad_file_shows_a_message_and_stores_nothing(self):
        response = self.post(menu_files=self.upload("menu.docx", b"PK\x03\x04"))
        self.assertContains(response, "Word or Google doc")
        self.assertEqual(MenuUpload.objects.count(), 0)

    def test_other_owners_and_runs_not_waiting_get_404(self):
        other, _ = make_owner("other@example.com", "Other Place")
        self.client.force_login(other)
        self.assertEqual(self.client.post("/app/competitive-analysis/menu/", {}).status_code, 404)
        self.run.report_stage = "done"
        self.run.save()
        self.client.force_login(self.user)
        self.assertEqual(self.client.post("/app/competitive-analysis/menu/skip/").status_code, 404)

    def test_findings_email_is_sent_again_when_the_chain_finishes_after_a_menu_request(self):
        from apps.workspace import report_chain

        self.run.notified_at = timezone.now()
        self.run.report_stage = "queued"
        self.run.save()
        with mock.patch.object(report_chain, "_run_steps"):
            report_chain.build(self.run.pk)
        self.assertEqual([m.subject for m in mail.outbox], ["Your standout findings are ready"])
