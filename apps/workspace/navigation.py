from django.urls import reverse

from .tool_catalog import TOOLS

ACCOUNT_NAV = [
    ("restaurant", "storefront", "My restaurant", "app-restaurant", None, False),
    ("settings", "settings", "Settings", "app-settings", None, False),
]


def _main_rows():
    """Overview, then every tool in the same format. Tools are never grouped or styled by price."""
    rows = [("overview", "space_dashboard", "Overview", "app-overview", None, False)]
    for tool in TOOLS:
        arg = None if tool["available"] else tool["key"]
        rows.append((tool["key"], tool["icon"], tool["title"], tool["url_name"], arg, not tool["available"]))
    return rows


def _items(rows, active):
    return [
        {
            "key": key, "icon": icon, "label": label, "soon": soon, "selected": key == active,
            "url": reverse(url_name, args=[arg] if arg else []),
        }
        for key, icon, label, url_name, arg, soon in rows
    ]


# Phone bottom tab bar: (key, short label, icon). Everything else goes under "More".
TAB_ROWS = [("overview", "Home", "home"), ("pricecheck", "Prices", "price_check"), ("specials", "Specials", "auto_awesome"), ("delivery", "Delivery", "delivery_dining")]


# A tool can swap the tab bar: "@name" is a tab that opens that dialog on the page instead of going to another page.
TAB_SETS = {"pricecheck": [("overview", "Home", "home"), ("pricecheck", "Prices", "price_check"), ("@pc-add-modal", "Add", "add_business")]}


def nav_context(active):
    main, account = _items(_main_rows(), active), _items(ACCOUNT_NAV, active)
    by_key = {item["key"]: item for item in main}
    tabs = []
    for key, label, icon in TAB_SETS.get(active, TAB_ROWS):
        if key.startswith("@"):
            tabs.append({"key": key, "label": label, "icon": icon, "selected": False, "opens": key[1:]})
        elif key in by_key:
            tabs.append({**by_key[key], "label": label, "icon": icon})
    tab_keys = {t["key"] for t in tabs}
    more = [item for item in main + account if item["key"] not in tab_keys]
    return {"nav_main": main, "nav_account": account, "active_nav": active, "nav_tabs": tabs, "nav_more": more,
            "more_selected": active not in tab_keys}
