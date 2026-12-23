from django.conf import settings
from django.urls import reverse

from .tool_catalog import TOOLS

ACCOUNT_NAV = [
    ("restaurant", "storefront", "My restaurant", "app-restaurant", None, False),
    ("subscription", "credit_card", "Subscription", "app-subscription", None, False),
    ("settings", "settings", "Settings", "app-settings", None, False),
]


def _main_rows(user=None):
    """Overview, then every tool in the same format. Tools are never grouped or styled by price.
    While PriceGap is the one owner product, the other tools are listed for staff only."""
    watch = ("watchlist", "star", "Watch list", "app-pricecheck-watchlist", None, False)
    new_dish = ("newdish", "add_circle", "Price a new dish", "app-pricecheck-newdish", None, False)
    rows = [("overview", "space_dashboard", "Overview", "app-overview", None, False)]
    show_all = bool(user is not None and user.is_staff) or not settings.STAFF_ONLY_TOOLS
    if not show_all:
        return [("pricecheck", "restaurant_menu", "My Menu", "app-pricecheck", None, False), new_dish, watch]
    for tool in TOOLS:
        if tool.get("staff_only") and not show_all:
            continue
        arg = None if tool["available"] else tool["key"]
        rows.append((tool["key"], tool["icon"], tool["title"], tool["url_name"], arg, not tool["available"]))
        if tool["key"] == "pricecheck":
            rows += [new_dish, watch]
    if watch not in rows:
        rows += [new_dish, watch]
    return rows


def _items(rows, active):
    return [
        {
            "key": key, "icon": icon, "label": label, "soon": soon, "selected": key == active,
            "url": reverse(url_name, args=[arg] if arg else []),
        }
        for key, icon, label, url_name, arg, soon in rows
    ]


def nav_context(active, user=None):
    main, account = _items(_main_rows(user), active), _items(ACCOUNT_NAV, active)
    by_key = {item["key"]: item for item in main + account}
    tabs = [
        {**by_key["pricecheck"], "label": "My Menu", "icon": "restaurant_menu"},
        by_key["watchlist"],
        {"key": "explore", "label": "Explore", "icon": "travel_explore",
         "url": reverse("app-neighborhood"), "opens": "app-explore",
         "selected": active in {"neighborhood", "opportunities", "newdish"}},
    ]
    tab_keys = {t["key"] for t in tabs}
    more = [item for item in main + account if item["key"] not in tab_keys and item["key"] != "newdish"]  # it is in Explore
    return {"nav_main": main, "nav_account": account, "active_nav": active, "nav_tabs": tabs, "nav_more": more,
            "more_selected": active not in tab_keys and active not in {"neighborhood", "opportunities", "newdish"}}
