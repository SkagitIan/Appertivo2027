from django.conf import settings
from django.urls import reverse

from .tool_catalog import TOOLS

ACCOUNT_NAV = [
    ("restaurant", "storefront", "My restaurant", "app-restaurant", None, False),
    ("monitoring", "monitoring", "Weekly monitoring", "app-monitoring", None, False),
    ("subscription", "credit_card", "Subscription", "app-subscription", None, False),
    ("settings", "settings", "Settings", "app-settings", None, False),
]


def _main_rows(user=None):
    """Overview, then every tool in the same format. Tools are never grouped or styled by price.
    While PriceGap is the one owner product, the other tools are listed for staff only."""
    rows = [("overview", "space_dashboard", "Overview", "app-overview", None, False)]
    show_all = bool(user is not None and user.is_staff) or not settings.STAFF_ONLY_TOOLS
    for tool in TOOLS:
        if tool.get("staff_only") and not show_all:
            continue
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
# Only what matters while PriceGap is the one product; the staff-only tools are under More.
TAB_ROWS = [("overview", "Home", "home"), ("pricecheck", "Prices", "price_check"), ("restaurant", "Restaurant", "storefront")]


# A tool can swap the tab bar: "@name" is a tab that opens that dialog on the page instead of going to another page.
TAB_SETS = {"pricecheck": [("overview", "Home", "home"), ("pricecheck", "Prices", "price_check"), ("@pc-add-choice", "Add", "add_business")]}


def nav_context(active, user=None):
    main, account = _items(_main_rows(user), active), _items(ACCOUNT_NAV, active)
    by_key = {item["key"]: item for item in main + account}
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
