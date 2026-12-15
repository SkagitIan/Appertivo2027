"""PriceGap plans, shown on the Subscription page and the public PriceGap page.

Display only: no payment is taken and nothing is stored (billing.py is a mock; there is no checkout). When real billing is added, the
owner's plan, renewal date and Cancel button belong on the Subscription page.
"""
from decimal import Decimal

PRICEGAP_ONE_TIME = Decimal("30")
PRICEGAP_MONTHLY = Decimal("20")


def plans():
    return [
        {"key": "one_time", "title": "30-day pass", "price": f"${PRICEGAP_ONE_TIME:.0f}", "unit": "one time",
         "points": ["30 days of PriceGap", "Add restaurants you know", "Price a new menu item against nearby menus"], "available": True},
        {"key": "monthly", "title": "Monitoring", "price": f"${PRICEGAP_MONTHLY:.0f}", "unit": "a month",
         "points": ["Everything in the 30-day pass", "Keeps watching nearby prices for you", "Cancel any time here"], "available": False},
    ]
