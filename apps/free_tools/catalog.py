"""Free tools that work without an account. `public` tools are listed in the sitemap."""

FREE_TOOLS = [
    {"key": "delivery-fee-calculator", "title": "Delivery Fee Calculator", "url_name": "free-delivery-calculator", "public": True,
     "description": "See what you keep from a delivery order after commission, fees, food cost, and packaging, and the menu price that would match dine-in dollars."},
    {"key": "menu-price-calculator", "title": "Menu Price & Food Cost Calculator", "url_name": "free-menu-price-calculator", "public": True,
     "description": "Cost a plate from its ingredients, then see food cost %, contribution margin, and the price a target food cost implies."},
]
FREE_TOOLS_BY_KEY = {tool["key"]: tool for tool in FREE_TOOLS}
