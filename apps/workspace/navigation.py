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


def nav_context(active):
    return {"nav_main": _items(_main_rows(), active), "nav_account": _items(ACCOUNT_NAV, active), "active_nav": active}
