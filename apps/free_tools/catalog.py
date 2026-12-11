"""Free tools that work without an account. `public` tools are listed in the sitemap."""

FREE_TOOLS = [
    {"key": "delivery-fee-calculator", "title": "Delivery Fee Calculator", "url_name": "free-delivery-calculator", "public": True,
     "description": "See what you keep from a delivery order after commission, fees, food cost, and packaging, and the menu price that would match dine-in dollars."},
    {"key": "menu-price-calculator", "title": "Menu Price & Food Cost Calculator", "url_name": "free-menu-price-calculator", "public": True,
     "description": "Cost a plate from its ingredients, then see food cost %, contribution margin, and the price a target food cost implies."},
]
FREE_TOOLS_BY_KEY = {tool["key"]: tool for tool in FREE_TOOLS}


# One section per free tool on /free-tools/. `url_name` is the page the main link goes to; `needs_account` tools say so.
SECTIONS = [
    {"key": "delivery", "title": "Delivery Menu Autopilot", "tag": "Free account", "art": "delivery-menu-mark.svg", "needs_account": True,
     "url_name": "product-delivery", "link_text": "How the Delivery Menu Autopilot works",
     "headline": "Know which dishes belong on delivery.",
     "body": "A dish that shines in your dining room can be a poor delivery order. Press one button and get a ranked delivery menu with the reason for every pick, the dishes to leave off, and new dishes to launch from ingredients you already buy.",
     "points": ["Ranked by estimated margin, guest favorites and how well each dish travels", "Compared with nearby menus and prices", "New dishes priced in line with your own menu"]},
    {"key": "specials", "title": "Generate Specials", "tag": "Free account", "art": "specials-mark.svg", "needs_account": True,
     "url_name": "product-specials", "link_text": "How Generate Specials works",
     "headline": "Turn what's in the walk-in into your best special.",
     "body": "List what you have on hand. We brainstorm several specials, score each on margin, stock use, kitchen effort and fit with your menu, area and current food trends, and recommend the one to run. Save and tag the ones you like.",
     "points": ["One recommended special, with why it won", "Priced against your own menu, never a repeat of it", "Save, tag and search the specials you like"]},
    {"key": "links", "title": "Track Links", "tag": "Free account", "art": "links-mark.svg", "needs_account": True,
     "url_name": "signup", "link_text": "Create a free account to track links",
     "headline": "See which campaigns actually bring guests back.",
     "body": "Make a short link and a QR code for a flyer, a table card or a social post, and see how many people used each one over the last 14 days. Add a label per place to learn which spot works.",
     "points": ["A QR code for every link", "Visits by day, and by the place you labeled", "Stores a time and a label per visit, nothing about the visitor"]},
    {"key": "delivery-fee-calculator", "title": "Delivery Fee Calculator", "tag": "No account needed", "art": "fee-calculator-mark.svg", "needs_account": False,
     "url_name": "free-delivery-calculator", "link_text": "Open the Delivery Fee Calculator",
     "headline": "See what you keep from a delivery order.",
     "body": "Enter an order total, the platform's commission and fees, your food cost and packaging. You get what you keep, and the menu price that would match your dine-in dollars.",
     "points": ["Commission, fees, food cost and packaging in one view", "The delivery price that matches dine-in dollars", "Your numbers are used on the page and never saved"]},
    {"key": "menu-price-calculator", "title": "Menu Price & Food Cost Calculator", "tag": "No account needed", "art": "menu-price-mark.svg", "needs_account": False,
     "url_name": "free-menu-price-calculator", "link_text": "Open the Menu Price Calculator",
     "headline": "Cost a plate and price it with confidence.",
     "body": "Add each ingredient's cost for a plate. See food cost percentage, contribution margin, and the price a target food cost implies.",
     "points": ["Plate cost from its ingredients", "Food cost % and margin per plate", "The price your target food cost calls for"]},
]
