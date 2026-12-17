"""PriceGap plan display uses the same USD amounts validated at checkout."""
from apps.billing import stripe_client


def plans():
    return [
        {"key": "one_time", "title": "30-day pass", "tagline": "Try it once", "price": stripe_client.display_price("one_time"), "unit": "one time",
         "points": ["30 days of PriceGap", "Check every dish against nearby menus", "See your neighborhood snapshot and map", "Find menu opportunities from nearby menus", "Price a new menu item before you print it", "Save dishes to your watch list", "Add restaurants you know"],
         "button": "Buy 30-day pass", "available": stripe_client.configured("one_time")},
        {"key": "monthly", "title": "Monitoring", "tagline": "Keep it watched", "price": stripe_client.display_price("monthly"), "unit": "a month",
         "points": ["Everything in the 30-day pass", "See menu opportunities as nearby menus change", "Every Monday: new competitors and menu changes", "An email of what changed, with up and down arrows on your list",
                    "Check again whenever you like", "Cancel any time"],
         "button": "Start monitoring", "available": stripe_client.configured("monthly")},
    ]
