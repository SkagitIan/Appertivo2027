from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.price_check.presentation import rows_from_comparison


class PriceGapPresentationTests(SimpleTestCase):
    subject = SimpleNamespace(latitude=Decimal("48.420000"), longitude=Decimal("-122.330000"))

    @staticmethod
    def venue(name, latitude):
        return SimpleNamespace(name=name, latitude=Decimal(str(latitude)), longitude=Decimal("-122.330000"))

    @staticmethod
    def match(venue, dish, price, strength):
        return {"venue": venue, "name": dish, "price": Decimal(str(price)), "strength": strength}

    def dish(self, name, price, matches, section="Entrees"):
        return {"tag": "S.1", "name": name, "section": section, "price": Decimal(str(price)) if price is not None else None, "matches": matches}

    def build(self, venues, dishes):
        return rows_from_comparison({"competitors": venues, "result": {"dishes": dishes}}, self.subject)[0]

    def test_boneless_ribeye_is_directional_when_evidence_is_mixed_and_distant(self):
        direct = self.venue("Cask & Cleaver Steakhouse", 48.440000)
        far = self.venue("The Black Cat", 48.722500)
        row = self.build([direct, far], [self.dish("Boneless Ribeye", 50, [
            self.match(direct.name, "Boneless Ribeye", 68, "exact"),
            self.match(far.name, "Le Chat Noir Steak", 55, "similar"),
        ])])

        self.assertEqual(row["status_key"], "directional")
        self.assertEqual((row["direct_match_count"], row["similar_match_count"]), (1, 1))
        self.assertEqual(row["observed_reference_display"], "$55.00–$68.00")
        self.assertIn("provisional reference", row["calculation"])
        self.assertIn("20.9 mi farthest comparison", row["evidence_summary"])

    def test_twelve_direct_comparisons_make_a_strong_signal(self):
        venues = [self.venue(f"Caesar {index}", 48.430000 + index / 10000) for index in range(12)]
        row = self.build(venues, [self.dish(
            "Classic Caesar", 9,
            [self.match(venue.name, "Classic Caesar", 11 + index % 2, "exact") for index, venue in enumerate(venues)],
            section="Salads",
        )])

        self.assertEqual(row["status_key"], "strong")
        self.assertEqual(row["valid_comparison_count"], 12)
        self.assertEqual(row["display_label"], "Strong signal")

    def test_breaded_prawns_expose_dollar_and_percentage_gap(self):
        venues = [self.venue(f"Prawn {index}", 48.430000 + index / 10000) for index in range(3)]
        row = self.build(venues, [self.dish(
            "Breaded Prawns", 18,
            [self.match(venue.name, "Breaded Prawns", 24, "exact") for venue in venues],
            section="Seafood",
        )])

        self.assertEqual(row["status_key"], "strong")
        self.assertEqual(row["gap_amount"], Decimal("-6"))
        self.assertEqual(row["gap_percent"], Decimal("-25"))
        self.assertEqual(row["gap_display"], "−$6.00 / −25%")

    def test_one_comparison_is_observed_not_a_median(self):
        venue = self.venue("One Place", 48.430000)
        row = self.build([venue], [self.dish("One Dish", 10, [self.match(venue.name, "One Dish", 12, "exact")])])

        self.assertEqual(row["status_key"], "directional")
        self.assertEqual(row["reference_label"], "Observed reference")
        self.assertIsNone(row["median"])

    def test_zero_comparisons_have_no_gap_or_reference(self):
        row = self.build([], [self.dish("Unmatched", 10, [])])

        self.assertEqual(row["status_key"], "no_usable")
        self.assertEqual(row["gap_display"], "—")
        self.assertIsNone(row["reference_price"])

    def test_loose_candidates_are_not_valid_price_comparisons(self):
        venue = self.venue("Loose Place", 48.430000)
        row = self.build([venue], [self.dish("Weak Dish", 10, [self.match(venue.name, "Different Dish", 12, "loose")])])

        self.assertEqual(row["status_key"], "no_usable")
        self.assertEqual(row["valid_comparison_count"], 0)
