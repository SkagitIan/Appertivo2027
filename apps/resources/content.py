"""Resource center article index. Each article body lives in templates/resources/articles/<slug>.html.

Articles teach formulas and methods. They do not quote invented statistics; where a number is shown it is labeled
as an example. `tool` optionally links to a free calculator that does the math for the reader.
"""

ARTICLES = [
    {"slug": "food-cost-percentage", "tags": ['food-cost'], "title": "How to calculate food cost percentage (with a worked example)",
     "description": "Food cost percentage in plain terms: the formula, how to cost a plate, and the mistakes that make the number look better than it is.",
     "category": "Food cost", "read_minutes": 6, "updated": "2026-12-09", "tool": "menu-price-calculator"},
    {"slug": "prime-cost", "tags": ['food-cost'], "title": "Prime cost: the one number to check every week",
     "description": "Prime cost is food and beverage cost plus labor, as a share of sales. Learn how to calculate it and what to do when it drifts.",
     "category": "Food cost", "read_minutes": 5, "updated": "2026-12-09", "tool": None},
    {"slug": "how-to-price-a-menu-item", "tags": ['menu', 'food-cost'], "title": "How to price a menu item without guessing",
     "description": "Three ways to set a menu price (target food cost, contribution margin, and market check) and how to combine them.",
     "category": "Menu", "read_minutes": 7, "updated": "2026-12-09", "tool": "menu-price-calculator"},
    {"slug": "delivery-app-fees", "tags": ['delivery'], "title": "What delivery apps really cost a restaurant",
     "description": "How to work out what you keep from a delivery order after commission, fees, and food cost, plus how to decide whether a menu markup makes sense.",
     "category": "Delivery", "read_minutes": 6, "updated": "2026-12-09", "tool": "delivery-fee-calculator"},
    {"slug": "read-a-vendor-invoice", "tags": ['vendors', 'food-cost'], "title": "How to read a vendor invoice and catch price creep",
     "description": "A short checklist for vendor invoices: what to compare, which items to watch, and how to keep a simple price log.",
     "category": "Vendors", "read_minutes": 5, "updated": "2026-12-09", "tool": None},
    {"slug": "menu-engineering-basics", "tags": ['menu'], "title": "Menu engineering basics: stars, plowhorses, puzzles, and dogs",
     "description": "A beginner's guide to sorting menu items by popularity and profit, and what to do with each group.",
     "category": "Menu", "read_minutes": 7, "updated": "2026-12-09", "tool": None},
    {"slug": "research-your-local-competitors", "tags": ['competitive'], "title": "How to research your local competitors in an afternoon",
     "description": "A repeatable manual process for comparing menus, prices, reviews, and positioning with the restaurants around you.",
     "category": "Competition", "read_minutes": 7, "updated": "2026-12-09", "tool": None},
    {"slug": "write-a-restaurant-special", "tags": ['specials', 'menu'], "title": "How to build a daily special that earns its spot",
     "description": "A simple framework for specials: use what you have, protect margin, keep the kitchen sane, and tell guests clearly.",
     "category": "Menu", "read_minutes": 5, "updated": "2026-12-09", "tool": None},
    {"slug": "track-marketing-with-qr-codes", "tags": ['links'], "title": "How to tell which flyer, table tent or ad actually works",
     "description": "Use one tracked link and QR code per place, compare scans over the same period, and read the numbers without overclaiming.",
     "category": "Marketing", "read_minutes": 5, "updated": "2026-12-11", "tool": None},
    {"slug": "menu-markup-for-delivery", "tags": ['delivery', 'menu'], "title": "Should you charge more on delivery apps? A way to decide dish by dish",
     "description": "Keep, raise or remove each dish on the delivery menu, based on your own commission, fees and packaging.",
     "category": "Delivery", "read_minutes": 5, "updated": "2026-12-11", "tool": "delivery-fee-calculator"},
    {"slug": "use-your-reviews-to-plan", "tags": ['competitive'], "title": "Turn your guest reviews into a plan",
     "description": "Sort reviews by topic and mood, spot repeated praise and complaints, and compare with nearby restaurants.",
     "category": "Competition", "read_minutes": 5, "updated": "2026-12-11", "tool": None},
    {"slug": "price-a-special", "tags": ['specials', 'food-cost'], "title": "How to price a special so it earns its spot",
     "description": "Cost the plate, check where it sits next to your menu, and limit the risk the first time you run it.",
     "category": "Menu", "read_minutes": 5, "updated": "2026-12-11", "tool": "menu-price-calculator"},

    {"slug": "why-daily-specials-matter", "tags": ["specials"], "title": "Why daily specials matter more than they look",
     "description": "A special is not a throwaway chalkboard line. It protects margin, cuts waste, rewards regulars and tests ideas cheaply.",
     "category": "Menu", "read_minutes": 5, "updated": "2026-12-11", "tool": None},
    {"slug": "turn-surplus-into-specials", "tags": ["specials", "food-cost"], "title": "Turn surplus ingredients into specials before they become waste",
     "description": "A walk-in check, a cheap-base-plus-accent rule and a made-up example for moving product at a profit.",
     "category": "Menu", "read_minutes": 6, "updated": "2026-12-11", "tool": "menu-price-calculator"},
    {"slug": "name-and-describe-a-special", "tags": ["specials"], "title": "How to name and describe a special so guests order it",
     "description": "Write the name, the one-sentence description and the server script that make a special easy to say yes to.",
     "category": "Menu", "read_minutes": 5, "updated": "2026-12-11", "tool": None},
    {"slug": "run-and-review-specials", "tags": ["specials", "menu"], "title": "How often to run specials, and how to tell which ones worked",
     "description": "A simple rhythm, a tracking sheet and rules for deciding what to repeat, change, or promote to the menu.",
     "category": "Menu", "read_minutes": 6, "updated": "2026-12-11", "tool": None},
]
ARTICLES_BY_SLUG = {a["slug"]: a for a in ARTICLES}
CATEGORIES = sorted({a["category"] for a in ARTICLES})

TAGS = {"delivery": "Delivery", "specials": "Specials", "menu": "Menu", "food-cost": "Food cost", "vendors": "Vendors", "competitive": "Competition", "links": "Marketing links"}


def for_tag(tag, limit=3, exclude=()):
    """Articles carrying a tag, newest first. Product pages use this to show the guides that belong to them."""
    found = [a for a in ARTICLES if tag in a.get("tags", []) and a["slug"] not in exclude]
    return sorted(found, key=lambda a: a["updated"], reverse=True)[:limit]
