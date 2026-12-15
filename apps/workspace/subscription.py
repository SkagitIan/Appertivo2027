"""PriceGap plans, shown on the Subscription page and the public home page: one price, two ways to pay.

$30 once for 30 days, or $30 a month for ongoing monitoring. A plan can be bought only when Stripe is configured for it
(`billing.stripe_client.configured`): key and Price ID set in the environment. Until then the page says it is not on sale yet.
The amount charged is the Stripe Price's; the figures here are display copy and must match it.
"""
from decimal import Decimal

from apps.billing import stripe_client

PRICEGAP_PRICE = Decimal("30")


def plans():
    price = f"${PRICEGAP_PRICE:.0f}"
    return [
        {"key": "one_time", "title": "30-day pass", "tagline": "Try it once", "price": price, "unit": "one time",
         "points": ["30 days of PriceGap", "Check every dish against nearby menus", "Add restaurants you know", "Price a new menu item before you print it"],
         "button": "Buy 30-day pass", "available": stripe_client.configured("one_time")},
        {"key": "monthly", "title": "Monitoring", "tagline": "Keep it watched", "price": price, "unit": "a month",
         "points": ["Everything in the 30-day pass", "Every Monday: new competitors and menu changes", "An email of what changed, with up and down arrows on your list",
                    "Check again whenever you like", "Cancel any time"],
         "button": "Start monitoring", "available": stripe_client.configured("monthly")},
    ]
