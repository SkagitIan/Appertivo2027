"""The six Appertivo tools, shown identically in the owner nav and on the overview.

`available` is True only where an owner can open something real today. Everything else is labeled
"Coming soon" so the app never implies a tool exists that has not been built.
"""

from decimal import Decimal

# Prices are display-only until Stripe is connected (see billing.py). They match the public pricing section.
FULL_TOOLKIT = {"key": "full_toolkit", "title": "Full toolkit", "price": Decimal("79"),
                "description": "Competitive Analysis, PriceWatcher, and Menu Analysis together."}

TOOLS = [
    {"key": "competitive", "staff_only": True, "free": False, "price": Decimal("49"), "icon": "query_stats", "title": "Competitive Analysis", "available": True,
     "description": "See how your restaurant compares with nearby competitors.",
     "cta": "See a sample report", "status": "Sample report", "url_name": "app-competitive"},
    {"key": "pricewatcher", "staff_only": True, "free": False, "price": Decimal("29"), "icon": "receipt_long", "title": "PriceWatcher", "available": False,
     "description": "Track cost spikes and compare supplier prices.",
     "cta": "Upload an invoice", "status": "Coming soon", "url_name": "app-tool"},
    {"key": "menu", "staff_only": True, "free": False, "price": Decimal("29"), "icon": "restaurant_menu", "title": "Menu Analysis", "available": False,
     "description": "Find the pricing, margin, and menu changes worth making.",
     "cta": "Upload your menu", "status": "Coming soon", "url_name": "app-tool"},
    {"key": "specials", "staff_only": True, "free": True, "price": Decimal("0"), "icon": "auto_awesome", "title": "Generate Specials", "available": True,
     "description": "Turn the ingredients you have into tonight's special.",
     "cta": "Draft a special", "status": "Ready", "url_name": "app-specials"},
    {"key": "links", "staff_only": True, "free": True, "price": Decimal("0"), "icon": "link", "title": "Track Links", "available": True,
     "description": "See which campaigns actually bring guests back.",
     "cta": "Create a tracking link", "status": "Early version", "url_name": "app-links"},
    {"key": "pricecheck", "staff_only": False, "free": True, "price": Decimal("0"), "icon": "price_check", "title": "Price Comparison", "available": True,
     "description": "See where your menu prices sit against the same dishes at nearby restaurants.",
     "cta": "Open my menu", "status": "New", "url_name": "app-pricecheck"},
    {"key": "delivery", "staff_only": True, "free": True, "price": Decimal("0"), "icon": "delivery_dining", "title": "Delivery Menu Autopilot", "available": True,
     "description": "Find the dishes worth putting on delivery, and new ones to launch.",
     "cta": "Build my delivery menu", "status": "Ready", "url_name": "app-delivery"},
]

# Pages for tools that are not built yet. Each explains the first step honestly.
SOON_PAGES = {
    "pricewatcher": {"title": "PriceWatcher", "icon": "receipt_long", "heading": "Keep your vendors honest.",
                     "intro": "PriceWatcher is designed to track the prices on your supplier invoices over time.",
                     "first_step": "Upload an invoice", "detail": "Add an invoice photo or PDF, and PriceWatcher will start your price history."},
    "menu": {"title": "Menu Analysis", "icon": "restaurant_menu", "heading": "Find the menu decisions worth making.",
             "intro": "Menu Analysis is designed to compare categories, prices, and opportunities across your menu.",
             "first_step": "Upload your menu", "detail": "Add your menu as a PDF or photo, and Menu Analysis will look for pricing and margin opportunities."},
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

