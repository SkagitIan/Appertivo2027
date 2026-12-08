from django.urls import reverse

# The "Free tools" item gets its "Soon" badge from CSS, so its soon flag stays False.
MAIN_NAV = [
    ("overview", "space_dashboard", "Overview", "app-overview", None, False),
    ("competitive", "query_stats", "Competitive Analysis", "app-competitive", None, False),
    ("menu", "restaurant_menu", "Menu Analysis", "app-tool", "menu", True),
    ("pricewatcher", "receipt_long", "PriceWatcher", "app-tool", "pricewatcher", True),
    ("free", "auto_awesome", "Free tools", "app-tool", "free", False),
]
ACCOUNT_NAV = [
    ("restaurant", "storefront", "My restaurant", "app-restaurant", None, False),
    ("settings", "settings", "Settings", "app-settings", None, False),
]


def _items(rows, active):
    return [
        {
            "key": key, "icon": icon, "label": label, "soon": soon, "selected": key == active,
            "url": reverse(url_name, args=[arg] if arg else []),
        }
        for key, icon, label, url_name, arg, soon in rows
    ]


def nav_context(active):
    return {"nav_main": _items(MAIN_NAV, active), "nav_account": _items(ACCOUNT_NAV, active), "active_nav": active}
