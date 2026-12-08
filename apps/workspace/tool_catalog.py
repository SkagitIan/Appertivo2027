"""Tool cards shown in the owner app. Only Competitive Analysis has anything an owner can open today."""

TOOLS = [
    {"key": "competitive", "kind": "core-tool", "icon": "query_stats", "tag": "CORE TOOL", "title": "Competitive Analysis",
     "description": "See how your restaurant compares in your local market.", "hint": "Sample report available",
     "url_name": "app-competitive", "arg": None, "action": "Open Competitive Analysis"},
    {"key": "pricewatcher", "kind": "core-tool", "icon": "receipt_long", "tag": "CORE TOOL", "title": "PriceWatcher",
     "description": "Track cost spikes and compare supplier prices.", "hint": "Coming soon",
     "url_name": "app-tool", "arg": "pricewatcher", "action": "Learn more"},
    {"key": "menu", "kind": "core-tool", "icon": "restaurant_menu", "tag": "CORE TOOL", "title": "Menu Analysis",
     "description": "Optimize pricing, margins, and menu appeal.", "hint": "Coming soon",
     "url_name": "app-tool", "arg": "menu", "action": "Learn more"},
    {"key": "specials", "kind": "free-tool", "icon": "auto_awesome", "tag": "FREE UTILITY", "title": "Generate Specials",
     "description": "Turn available ingredients into tonight's offer.", "hint": "Coming soon",
     "url_name": "app-tool", "arg": "free", "action": "Learn more"},
    {"key": "links", "kind": "free-tool", "icon": "link", "tag": "FREE UTILITY", "title": "Track Links",
     "description": "Measure which campaigns bring guests back.", "hint": "Coming soon",
     "url_name": "app-tool", "arg": "free", "action": "Learn more"},
    {"key": "delivery", "kind": "free-tool", "icon": "compare_arrows", "tag": "FREE UTILITY", "title": "Delivery Comparisons",
     "description": "See what third-party delivery fees are costing you.", "hint": "Coming soon",
     "url_name": "app-tool", "arg": "free", "action": "Learn more"},
]

SOON_PAGES = {
    "menu": {"title": "Menu Analysis", "heading": "Find the menu decisions worth making.", "icon": "restaurant_menu",
             "intro": "Menu Analysis is designed to compare categories, prices, and opportunities across your menu.",
             "items": []},
    "pricewatcher": {"title": "PriceWatcher", "heading": "Keep your vendors honest.", "icon": "receipt_long",
                     "intro": "PriceWatcher is designed to track invoice item prices and changes over time.",
                     "items": []},
    "free": {"title": "Free tools", "heading": "Useful tools between services.", "icon": "auto_awesome",
             "intro": "These free tools are planned for every Appertivo account.",
             "items": ["Generate Specials", "Track Links", "Compare Delivery Services"]},
}
