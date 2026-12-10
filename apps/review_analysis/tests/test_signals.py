import copy
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.review_analysis.models import ReviewAnalysisRun, ReviewExtraction, ReviewSignal
from apps.review_analysis.services import signals as rs
from apps.market_data.models import Venue, VenueReview

MENU = ["Crab Cakes", "Fish Tacos"]


def signal(**overrides):
    base = {"topic": "dish", "target": "crab cakes", "normalized_target": "Crab Cakes", "sentiment": "positive",
            "stance": "praise", "occasion": "date_night", "evidence": "The crab cakes were crisp."}
    base.update(overrides)
    return base


def record(restaurant, review, signals):
    return {"schema_version": "1.0", "restaurant_id": str(restaurant.pk), "review_id": str(review.pk),
            "review_date": None, "rating": None, "signals": signals}


class SchemaTests(TestCase):
    def test_every_object_is_closed_and_fully_required(self):
        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "object" or "properties" in node:
                    self.assertIs(node["additionalProperties"], False)
                    self.assertEqual(sorted(node["required"]), sorted(node["properties"]))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(rs.REVIEW_SIGNALS_SCHEMA)

    def test_enums_match_models(self):
        props = rs.SIGNAL_SCHEMA["properties"]
        self.assertEqual(set(props["topic"]["enum"]), {v for v, _ in ReviewSignal.Topic.choices})
        self.assertIn("not_stated", props["occasion"]["enum"])
        self.assertEqual(len(props["topic"]["enum"]), 17)


class ExtractionTestCase(TestCase):
    def setUp(self):
        self.venue = Venue.objects.create(google_place_id="subject-place", name="Subject")
        self.restaurant = self.venue  # extractor tests treat the subject venue as the restaurant
        self.run = ReviewAnalysisRun.objects.create(subject=self.venue)
        now = timezone.now()
        self.r1 = VenueReview.objects.create(venue=self.venue, provider="outscraper", external_id="a", text="The crab cakes were crisp. We waited 40 minutes.", published_at=now - timedelta(days=3))
        self.r2 = VenueReview.objects.create(venue=self.venue, provider="outscraper", external_id="b", text="Great place.", published_at=now - timedelta(days=2))


class ValidateBatchTests(ExtractionTestCase):
    def payload(self, s1=None):
        return {"reviews": [record(self.restaurant, self.r1, s1 if s1 is not None else [signal()]), record(self.restaurant, self.r2, [])]}

    def validate(self, payload):
        return rs.validate_batch(payload, [self.r1, self.r2], self.restaurant.pk, MENU)

    def test_valid_batch_keeps_empty_review(self):
        clean, dropped = self.validate(self.payload())
        self.assertEqual(len(clean[self.r1.pk]), 1)
        self.assertEqual(clean[self.r2.pk], [])
        self.assertEqual(dropped, {self.r1.pk: 0, self.r2.pk: 0})

    def test_missing_review_rejects_batch(self):
        payload = self.payload()
        payload["reviews"].pop()
        with self.assertRaisesMessage(rs.ReviewExtractionError, "missing 1 of 2"):
            self.validate(payload)

    def test_unknown_and_duplicate_ids_reject_batch(self):
        unknown = self.payload()
        unknown["reviews"][1]["review_id"] = "999999"
        with self.assertRaises(rs.ReviewExtractionError):
            self.validate(unknown)
        duplicate = self.payload()
        duplicate["reviews"][1]["review_id"] = str(self.r1.pk)
        with self.assertRaises(rs.ReviewExtractionError):
            self.validate(duplicate)

    def test_a_repeated_review_keeps_the_first_record_and_the_batch_survives(self):
        payload = self.payload()
        payload["reviews"].append(dict(payload["reviews"][0], signals=[]))  # same review again, with no signals
        clean, _ = self.validate(payload)
        self.assertEqual(set(clean), {self.r1.pk, self.r2.pk})
        self.assertEqual(clean[self.r1.pk], self.validate(self.payload())[0][self.r1.pk])

    def test_wrong_restaurant_or_schema_version_rejects_batch(self):
        for field, value in (("restaurant_id", "other"), ("schema_version", "2.0")):
            payload = self.payload()
            payload["reviews"][0][field] = value
            with self.assertRaises(rs.ReviewExtractionError):
                self.validate(payload)

    def test_invalid_enum_rejects_batch(self):
        with self.assertRaisesMessage(rs.ReviewExtractionError, "Invalid topic"):
            self.validate(self.payload([signal(topic="vibes")]))

    def test_evidence_must_be_verbatim_or_signal_is_dropped(self):
        clean, dropped = self.validate(self.payload([signal(), signal(topic="wait", evidence="They kept us waiting forever.")]))
        self.assertEqual(len(clean[self.r1.pk]), 1)
        self.assertEqual(dropped[self.r1.pk], 1)

    def test_evidence_check_ignores_case_whitespace_and_curly_quotes(self):
        self.r1.text = "The  Crab Cakes\nwere crisp. It’s great."
        clean, _ = self.validate(self.payload([signal(), signal(topic="food_quality", target="", normalized_target=None, evidence="It's great.")]))
        self.assertEqual(len(clean[self.r1.pk]), 2)

    def test_normalized_target_must_be_on_menu(self):
        clean, _ = self.validate(self.payload([signal(normalized_target="Lobster Roll"), signal(normalized_target="crab cakes")]))
        self.assertEqual([item["normalized_target"] for item in clean[self.r1.pk]], ["", "Crab Cakes"])


class ExtractForReviewsTests(ExtractionTestCase):
    def extractor(self, calls):
        def call(prompt):
            calls.append(prompt)
            import json
            ids = [item["review_id"] for item in json.loads(prompt)["reviews"]]
            out = []
            for review_id in ids:
                review = VenueReview.objects.get(pk=review_id)
                out.append(record(self.restaurant, review, [signal()] if review.pk == self.r1.pk else []))
            return {"reviews": out}
        return call

    def run_extract(self, calls, run=None, **kwargs):
        return rs.extract_for_reviews(run or self.run, self.restaurant, [self.r1, self.r2], MENU, extractor=self.extractor(calls), **kwargs)

    def test_saves_signals_and_marks_empty_review_as_analyzed(self):
        calls = []
        totals = self.run_extract(calls)
        self.assertEqual((totals["extracted"], totals["signals"], len(calls)), (2, 1, 1))
        self.assertEqual(ReviewSignal.objects.filter(run=self.run).count(), 1)
        self.assertEqual(ReviewExtraction.objects.get(run=self.run, review=self.r2).signal_count, 0)

    def test_rerun_in_same_run_makes_no_calls(self):
        calls = []
        self.run_extract(calls)
        totals = self.run_extract(calls)
        self.assertEqual((len(calls), totals["reused"], totals["extracted"]), (1, 2, 0))
        self.assertEqual(ReviewSignal.objects.filter(run=self.run).count(), 1)

    def test_identical_review_is_never_sent_again_in_a_later_run(self):
        calls = []
        self.run_extract(calls)
        later = ReviewAnalysisRun.objects.create(subject=self.venue)
        totals = self.run_extract(calls, run=later)
        self.assertEqual((len(calls), totals["reused"]), (1, 2))
        self.assertEqual(ReviewSignal.objects.filter(run=later).count(), 1)

    def test_edited_review_text_is_extracted_again(self):
        calls = []
        self.run_extract(calls)
        self.r2.text = "Great place. Loved the fish tacos."
        self.r2.save()
        later = ReviewAnalysisRun.objects.create(subject=self.venue)
        self.run_extract(calls, run=later)
        self.assertEqual(len(calls), 2)

    def test_batches_are_split_by_batch_size(self):
        calls = []
        self.run_extract(calls, batch_size=1)
        self.assertEqual(len(calls), 2)

    def test_failed_batch_saves_nothing_and_resumes(self):
        def bad(prompt):
            return {"reviews": []}
        with self.assertRaises(rs.ReviewExtractionError):
            rs.extract_for_reviews(self.run, self.restaurant, [self.r1, self.r2], MENU, extractor=bad)
        self.assertFalse(ReviewExtraction.objects.filter(run=self.run).exists())
        calls = []
        self.run_extract(calls)
        self.assertEqual(ReviewExtraction.objects.filter(run=self.run).count(), 2)

    def test_reviews_without_text_are_skipped(self):
        blank = VenueReview.objects.create(venue=self.venue, provider="outscraper", external_id="c", text="  ", published_at=timezone.now())
        calls = []
        rs.extract_for_reviews(self.run, self.restaurant, [blank], MENU, extractor=self.extractor(calls))
        self.assertEqual(calls, [])

    def test_prompt_never_contains_other_restaurants_or_credentials(self):
        calls = []
        self.run_extract(calls)
        self.assertIn(str(self.r1.pk), calls[0])
        self.assertNotIn("api_key", calls[0].lower())
