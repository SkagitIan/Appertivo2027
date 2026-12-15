"""Public calculators. GET-driven so results are shareable links; nothing is stored."""
from decimal import Decimal

from django.shortcuts import render

from . import calculators as calc
from .catalog import FREE_TOOLS, SECTIONS

HUNDRED = Decimal("100")


def index(request):
    return render(request, "free_tools/index.html", {"sections": SECTIONS, "tools": FREE_TOOLS})


def _read(request, name, errors, default=None, minimum=Decimal("0"), maximum=Decimal("100000")):
    raw = request.GET.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return calc.parse_decimal(raw, minimum, maximum)
    except ValueError:
        errors[name] = "Enter a valid number."
        return default


def delivery_calculator(request):
    errors = {}
    values = {name: request.GET.get(name, "") for name in ("subtotal", "commission", "other_fees", "food_cost", "packaging", "promo")}
    result = None
    if "subtotal" in request.GET:
        subtotal = _read(request, "subtotal", errors, minimum=Decimal("0.01"))
        if subtotal is None and "subtotal" not in errors:
            errors["subtotal"] = "Enter the order subtotal."
        commission = _read(request, "commission", errors, Decimal("0"), maximum=HUNDRED)
        other = _read(request, "other_fees", errors, Decimal("0"), maximum=HUNDRED)
        food = _read(request, "food_cost", errors, Decimal("0"), maximum=HUNDRED)
        packaging = _read(request, "packaging", errors, Decimal("0"))
        promo = _read(request, "promo", errors, Decimal("0"))
        if not errors:
            result = calc.delivery_breakdown(subtotal, commission, other, food, packaging, promo)
    return render(request, "free_tools/delivery.html", {"values": values, "errors": errors, "result": result})


def menu_price_calculator(request):
    errors = {}
    names = request.GET.getlist("ingredient")
    costs = request.GET.getlist("cost")
    rows = []
    for index in range(max(len(names), len(costs), 5)):
        rows.append({"name": names[index] if index < len(names) else "", "cost": costs[index] if index < len(costs) else ""})
    values = {"price": request.GET.get("price", ""), "target": request.GET.get("target", "")}
    result = None
    if request.GET:
        ingredients = []
        for index, row in enumerate(rows):
            if row["cost"].strip() == "":
                continue
            try:
                ingredients.append((row["name"].strip()[:80], calc.parse_decimal(row["cost"])))
            except ValueError:
                row["error"] = "Enter a valid cost."
                errors[f"cost{index}"] = True
        price = _read(request, "price", errors, minimum=Decimal("0.01"))
        target = _read(request, "target", errors, minimum=Decimal("1"), maximum=Decimal("99"))
        if not ingredients and not errors:
            errors["ingredients"] = "Add at least one ingredient cost."
        if not errors:
            result = calc.menu_pricing(calc.plate_cost(ingredients), price, target)
    return render(request, "free_tools/menu_price.html", {"rows": rows, "values": values, "errors": errors, "result": result})


FAQ = [
    ("Is the Delivery Menu Autopilot really free?",
     "Yes. It is free in a free Appertivo account. There is nothing to buy and no card to enter. To keep costs fair we limit it to a few builds per day per restaurant."),
    ("Does it connect to DoorDash, Uber Eats or Grubhub?",
     "No. It does not log in to or change anything on a delivery platform. It gives you a ranked list with reasons and a copy-ready version, and you enter your choices on whichever platforms you use."),
    ("How does it know which dishes make the most money?",
     "It judges each dish from its ingredients and its price: simple, low-cost ingredients at a solid price score higher than premium proteins at a modest price. That is an informed estimate, not your real food cost, so check the top and bottom of the list against your own numbers."),
    ("Where does the data come from?",
     "Your menu (read from your website or pasted by you), what guests say about your dishes in their reviews, what nearby restaurants sell and charge, and what your area is known for. It does not collect anything from delivery apps."),
    ("What if my menu has no prices?",
     "The ranking still works. We just won't suggest prices for new dishes, because we don't invent a price without a printed price to anchor it to."),
    ("Will it work for a steakhouse or fine dining restaurant?",
     "Yes, and it is built to respect the concept. It uses what Google says about your restaurant, so a steakhouse gets steakhouse-style launch ideas, and it will keep delicate or must-be-eaten-now dishes off the delivery menu."),
]


def _product_jsonld(url_name, name, description, faq):
    import json

    from django.conf import settings
    from django.urls import reverse

    site = settings.SITE_URL.rstrip("/")
    url = site + reverse(url_name)
    return json.dumps([
        {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": name, "url": url, "applicationCategory": "BusinessApplication",
         "operatingSystem": "Web", "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"}, "description": description,
         "publisher": {"@type": "Organization", "name": "Appertivo", "url": site}},
        {"@context": "https://schema.org", "@type": "FAQPage",
         "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Appertivo", "item": site + "/"},
            {"@type": "ListItem", "position": 2, "name": "Free tools", "item": site + reverse("free-tools-index")},
            {"@type": "ListItem", "position": 3, "name": name, "item": url}]},
    ])


def delivery_autopilot(request):
    jsonld = _product_jsonld("product-delivery", "Delivery Menu Autopilot",
                             "A free tool that ranks a restaurant's dishes for delivery by estimated margin, guest favorites and how well they travel, and suggests new delivery dishes made from ingredients the kitchen already has.", FAQ)
    return render(request, "free_tools/delivery_autopilot.html", {"faq": FAQ, "jsonld": jsonld})


SPECIALS_FAQ = [
    ("Is Generate Specials really free?",
     "Yes. It is free in a free Appertivo account. There is nothing to buy and no card to enter. To keep costs fair we limit each restaurant to about 20 searches a week."),
    ("Why does it give me one special instead of a list?",
     "A list of ten ideas still leaves you to decide. It brainstorms several candidates, then a second review scores each one on margin, how well it uses your stock, how easily your kitchen can run it, fit with your concept, local and trend fit, and how likely guests are to order it. You get the winner and the reasons. Ask again for a different one; it never repeats a special it already gave you or one you saved."),
    ("Does it know my real food costs?",
     "No. Margin is a judgment from the ingredients and the price, not your measured cost. The tool says so on every result. Cost the plate and taste it before it goes on the board."),
    ("What does it use besides the ingredients I list?",
     "Your menu and prices, what your area is known for and grows, a monthly brief of what is trending in US restaurants, the date, and your earlier thumbs and saved specials. It never repeats a dish already on your menu."),
    ("Can I keep the specials I like?",
     "Yes. Save any result, tag it (for example seafood or winter) and search your saved specials by tag. What you save also helps the next search suggest more like it."),
    ("Will it work for a steakhouse or fine dining restaurant?",
     "Yes. It reads what Google says about your restaurant and your own menu, so a steakhouse gets steakhouse specials, not tacos."),
    ("Where does the photo come from?",
     "It is an AI-generated image made from a detailed description of the dish, so it shows what the special could look like, not a photo of your kitchen's plate. Use it for inspiration or as a placeholder."),
    ("Do the specials on this page belong to real restaurants?",
     "They are recent specials generated by owners using the tool. We show only the dish name, description, price and AI image, never the restaurant's name or account. Deleting a special from your list removes it from this page."),
]


def specials_product(request):
    jsonld = _product_jsonld("product-specials", "Generate Specials",
                             "A free tool that recommends one menu special from the ingredients a restaurant has on hand, scored for margin, stock use, kitchen effort, concept fit and local and national food trends.", SPECIALS_FAQ)
    from apps.specials import public

    return render(request, "free_tools/specials_product.html", {"faq": SPECIALS_FAQ, "jsonld": jsonld, "recent": public.recent()})


def specials_public_photo(request, request_id):
    """The photo of a special that is eligible for the public gallery (no restaurant is named anywhere)."""
    from django.http import Http404, HttpResponse

    from apps.specials import public
    from apps.specials.models import SpecialRequest

    record = SpecialRequest.objects.select_related("restaurant").filter(pk=request_id).first()
    if record is None or not public.eligible(record):
        raise Http404
    response = HttpResponse(bytes(record.image), content_type="image/jpeg")
    response["Cache-Control"] = "public, max-age=3600"
    return response


PRICEGAP_FAQ = [
    ("What does PriceGap compare?",
     "Your menu prices against the same kind of dish at nearby restaurants, using the menus those restaurants publish. A burger is compared with burgers, a ribeye with ribeyes. It shows what others charge and where you sit. It never tells you what to charge."),
    ("How do you find the nearby restaurants?",
     "From Google's listings around you, then we read each restaurant's own website menu. If you know a place we missed, add it by name and we will read its menu, or upload the menu yourself."),
    ("How accurate is it?",
     "It is only as current as the menus restaurants post online, and an AI model picks which dishes are the same kind of dish, so a few matches can be off. You can remove any match you do not agree with. Portions and food cost are not compared."),
    ("What if I want to add a new dish to my menu?",
     "Type the dish, for example a fish sandwich. PriceGap looks through nearby menus for the same kind of dish, even when it is named differently, and shows what each charges. You can enter a price you are considering to see where it would sit."),
    ("How much does it cost?",
     "Planned pricing is $30 once for 30 days of access, including adding restaurants and pricing new menu items, and $20 a month to also have PriceGap keep watching for you (monitoring is not built yet). Billing is not switched on, so nothing is charged today."),
    ("Is PriceGap an Appertivo product?",
     "Yes. Appertivo builds tools for independent restaurant owners, and PriceGap is the one we are focused on."),
]


def pricegap(request):
    import json

    from django.conf import settings
    from django.urls import reverse

    site = settings.SITE_URL.rstrip("/")
    jsonld = json.dumps([
        {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "PriceGap", "url": site + reverse("pricegap"), "applicationCategory": "BusinessApplication",
         "operatingSystem": "Web", "description": "Compare your restaurant's menu prices with the same dishes at nearby restaurants, and see what others charge before you price a new dish.",
         "publisher": {"@type": "Organization", "name": "Appertivo", "url": site}},
        {"@context": "https://schema.org", "@type": "FAQPage",
         "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in PRICEGAP_FAQ]},
    ])
    from apps.workspace.subscription import plans

    return render(request, "free_tools/pricegap.html", {"faq": PRICEGAP_FAQ, "jsonld": jsonld, "plans": plans()})
