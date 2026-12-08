"""The six Appertivo tools, shown identically in the owner nav and on the overview.

`available` is True only where an owner can open something real today. Everything else is labeled
"Coming soon" so the app never implies a tool exists that has not been built.
"""

from decimal import Decimal

# Prices are display-only until Stripe is connected (see billing.py). They match the public pricing section.
FULL_TOOLKIT = {"key": "full_toolkit", "title": "Full toolkit", "price": Decimal("79"),
                "description": "Competitive Analysis, PriceWatcher, and Menu Analysis together."}

TOOLS = [
    {"key": "competitive", "free": False, "price": Decimal("49"), "icon": "query_stats", "title": "Competitive Analysis", "available": True,
     "description": "See how your restaurant compares with nearby competitors.",
     "cta": "See a sample report", "status": "Sample report", "url_name": "app-competitive"},
    {"key": "pricewatcher", "free": False, "price": Decimal("29"), "icon": "receipt_long", "title": "PriceWatcher", "available": False,
     "description": "Track cost spikes and compare supplier prices.",
     "cta": "Upload an invoice", "status": "Coming soon", "url_name": "app-tool"},
    {"key": "menu", "free": False, "price": Decimal("29"), "icon": "restaurant_menu", "title": "Menu Analysis", "available": False,
     "description": "Find the pricing, margin, and menu changes worth making.",
     "cta": "Upload your menu", "status": "Coming soon", "url_name": "app-tool"},
    {"key": "specials", "free": True, "price": Decimal("0"), "icon": "auto_awesome", "title": "Generate Specials", "available": False,
     "description": "Turn the ingredients you have into tonight's special.",
     "cta": "Draft a special", "status": "Coming soon", "url_name": "app-tool"},
    {"key": "links", "free": True, "price": Decimal("0"), "icon": "link", "title": "Track Links", "available": False,
     "description": "See which campaigns actually bring guests back.",
     "cta": "Create a tracking link", "status": "Coming soon", "url_name": "app-tool"},
    {"key": "delivery", "free": True, "price": Decimal("0"), "icon": "compare_arrows", "title": "Delivery Comparisons", "available": False,
     "description": "See what delivery apps really cost you.",
     "cta": "Compare delivery fees", "status": "Coming soon", "url_name": "app-tool"},
]

# Pages for tools that are not built yet. Each explains the first step honestly.
SOON_PAGES = {
    "pricewatcher": {"title": "PriceWatcher", "icon": "receipt_long", "heading": "Keep your vendors honest.",
                     "intro": "PriceWatcher is designed to track the prices on your supplier invoices over time.",
                     "first_step": "Upload an invoice", "detail": "Add an invoice photo or PDF, and PriceWatcher will start your price history."},
    "menu": {"title": "Menu Analysis", "icon": "restaurant_menu", "heading": "Find the menu decisions worth making.",
             "intro": "Menu Analysis is designed to compare categories, prices, and opportunities across your menu.",
             "first_step": "Upload your menu", "detail": "Add your menu as a PDF or photo, and Menu Analysis will look for pricing and margin opportunities."},
    "specials": {"title": "Generate Specials", "icon": "auto_awesome", "heading": "Turn what you have into tonight's special.",
                 "intro": "Generate Specials is designed to suggest specials from the ingredients you already have.",
                 "first_step": "Draft a special", "detail": "Tell it what you have on hand, and it will draft a special for you to adjust."},
    "links": {"title": "Track Links", "icon": "link", "heading": "Know which campaigns bring guests back.",
              "intro": "Track Links is designed to measure the clicks your campaigns earn.",
              "first_step": "Create a tracking link", "detail": "Make one link per campaign, and see which ones guests actually use."},
    "delivery": {"title": "Delivery Comparisons", "icon": "compare_arrows", "heading": "See what delivery apps really cost you.",
                 "intro": "Delivery Comparisons is designed to show how each delivery service's fees affect your margins.",
                 "first_step": "Compare delivery fees", "detail": "Enter your typical order and compare what each service takes."},
}


FREE_KEYS = [tool["key"] for tool in TOOLS if tool["free"]]
PAID_KEYS = [tool["key"] for tool in TOOLS if not tool["free"]]
TOOLS_BY_KEY = {tool["key"]: tool for tool in TOOLS}


def monthly_total(paid_keys):
    """Price of the chosen paid tools. Picking all of them costs the bundle price, not the sum."""
    chosen = {key for key in paid_keys if key in PAID_KEYS}
    if chosen == set(PAID_KEYS):
        return FULL_TOOLKIT["price"]
    return sum((TOOLS_BY_KEY[key]["price"] for key in chosen), Decimal("0"))
