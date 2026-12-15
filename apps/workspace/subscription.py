"""PriceGap plans, shown on the Subscription page and the public home page.

A plan can be bought only when Stripe is configured for it (`billing.stripe_client.configured`): key and Price ID set in the environment.
Until then the page says it is not on sale yet. Prices here are display copy; the amount charged is the Stripe Price's.
"""
from decimal import Decimal

from apps.billing import stripe_client

PRICEGAP_ONE_TIME = Decimal("30")
PRICEGAP_MONTHLY = Decimal("20")


def plans():
    return [
        {"key": "one_time", "title": "30-day pass", "price": f"${PRICEGAP_ONE_TIME:.0f}", "unit": "one time",
         "points": ["30 days of PriceGap", "Add restaurants you know", "Price a new menu item against nearby menus"], "available": stripe_client.configured("one_time")},
        {"key": "monthly", "title": "Monitoring", "price": f"${PRICEGAP_MONTHLY:.0f}", "unit": "a month",
         "points": ["Everything in the 30-day pass", "Every Monday: new competitors and menu changes", "An email of what changed, and up and down arrows on your list",
                    "Check again whenever you like", "Cancel any time"], "available": stripe_client.configured("monthly")},
    ]
