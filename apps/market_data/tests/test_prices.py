from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from apps.market_data.services.prices import comparison_price, normalized_price_options


class ComparisonPriceTests(TestCase):
    def item(self, **values):
        defaults = {"price_options": [], "price_text": "", "price_min": None, "price_max": None}
        defaults.update(values)
        return SimpleNamespace(**defaults)

    def test_displayed_half_price_does_not_replace_full_price(self):
        self.assertEqual(comparison_price(self.item(price_text="14 / 8 half", price_min=Decimal("8"))), Decimal("14.00"))

    def test_add_on_uses_the_first_base_amount(self):
        item = self.item(price_text="$15.59; Add 2 eggs for $5.79.", price_min=Decimal("5.79"))
        self.assertEqual(comparison_price(item), Decimal("15.59"))

    def test_structured_options_prefer_full_label(self):
        item = self.item(price_options=normalized_price_options([
            {"label": "half", "price": 8}, {"label": "full", "price": 14},
        ]), price_min=Decimal("8"))
        self.assertEqual(comparison_price(item), Decimal("14.00"))
