"""The competitive scorecard: everything is computed from saved market data, never from a provider call.

`gather(run)` reads the database into plain dicts; `build(data)` turns those into template-ready sections.
Keeping the two apart lets tests feed `build` hand-made data.
"""
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median
from urllib.parse import urlparse

from django.conf import settings
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, ExtractedMenu, Region, RegionalProfile, Venue
from apps.market_data.services.usable import with_text_reviews
from apps.market_data.services.menu_tags import TAGS

ORANGE, OTEXT, GREEN, GREY = "#ff5b35", "#c2410c", "#3f8f35", "#596166"
WEEKS = 13
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DRINK_WORDS = re.compile(
    r"wine|cocktail|beer|whisk|bourbon|\brum\b|vodka|scotch|\bgin\b|tequila|mezcal|cider|drink|beverage|spirit|\bsake\b|"
    r"mocktail|alcohol|martini|margarita|\bbrews?\b|\btaps?\b|soda|coffee|espresso|\btea\b|liqueur|cordial|champagne|sparkling",
    re.I,
)


# ---------------------------------------------------------------------------
# Reading the database
# ---------------------------------------------------------------------------

def latest_run(restaurant):
    """The newest finished acquisition run for this restaurant, or None."""
    if restaurant is None:
        return None
    done = [AcquisitionRun.Status.COMPLETE, AcquisitionRun.Status.PARTIAL]
    return (AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.FULL, status__in=done)
            .select_related("subject").first())


def report_badge(restaurant):
    """What the overview's Competitive Analysis card should say: a new report, one in progress, or nothing."""
    if restaurant is None:
        return None
    if AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.FULL, owner_review=True,
                                     status=AcquisitionRun.Status.RUNNING).exists():
        return {"label": "In progress", "line": "Your competitive analysis is being built.", "cta": "Watch progress"}
    run = latest_run(restaurant)
    if run is None:
        return None
    when = (run.finished_at or run.created_at).strftime("%B")
    if run.owner_viewed_at is None:
        return {"label": "New report", "new": True, "line": f"Your {when} report is ready: see where you stand and the moves to make first.",
                "cta": "Open your report"}
    return {"label": "Report ready", "line": f"Your {when} report: where you stand against nearby restaurants.", "cta": "Open your report"}


def _price_range(places):
    pr = places.get("price_range") or {}
    lo = (pr.get("startPrice") or {}).get("units")
    hi = (pr.get("endPrice") or {}).get("units")
    return (int(lo) if lo else None), (int(hi) if hi else None)


def _hours_from_periods(periods):
    """Google periods (day 0 = Sunday) to Mon..Sun lists of (open, close) in hours; close past midnight goes above 24."""
    week = [[] for _ in range(7)]
    for p in periods or []:
        o, c = p.get("open") or {}, p.get("close") or {}
        if "day" not in o:
            continue
        start = o.get("hour", 0) + o.get("minute", 0) / 60
        if not c:  # open 24 hours
            week[(o["day"] - 1) % 7].append((0.0, 24.0))
            continue
        end = c.get("hour", 0) + c.get("minute", 0) / 60
        if c.get("day", o["day"]) != o["day"] or end <= start:
            end += 24
        week[(o["day"] - 1) % 7].append((start, end))
    return [sorted(day) or None for day in week]


def _menu_items(venue):
    menu = ExtractedMenu.current_for(venue)
    if menu is None:
        return None, False
    return [
        {"name": i.name, "category": i.category, "description": i.description, "ingredients": i.ingredients_explicit or [],
         "price": float(i.price_min) if i.price_min is not None else None, "tags": i.tags or []}
        for i in menu.items.all()
    ], menu.tags_version > 0


def venue_input(venue, *, you=False):
    places = venue.places_normalized or {}
    lo, hi = _price_range(places)
    menu, tagged = _menu_items(venue)
    return {
        "id": str(venue.pk), "name": venue.name, "you": you, "website": venue.website,
        "rating": places.get("rating"), "count": places.get("user_rating_count"),
        "attributes": places.get("service_attributes") or {},
        "price_lo": lo, "price_hi": hi,
        "hours": _hours_from_periods((places.get("regular_opening_hours") or {}).get("periods")),
        "reviews": [
            {"rating": float(r.rating) if r.rating is not None else None, "published_at": r.published_at,
             "text": r.text, "responded": bool(r.owner_response)}
            for r in venue.reviews.filter(provider="outscraper").exclude(published_at=None)
        ],
        "menu": menu, "tagged": tagged,
        "search": [s.link for s in venue.search_results.order_by("query", "position")[:10]],
        "social": [(p.platform, p.source) for p in venue.social_profiles.all()],
    }


def _region_input(subject):
    region = Region.objects.filter(city=subject.city, region=subject.region or "", country_code=subject.country_code or "").first()
    profile = RegionalProfile.objects.filter(region=region).first() if region else None
    if profile is None:
        return None
    return {
        "city": region.city, "summary": profile.area_summary, "trade_area": profile.trade_area,
        "findings": [
            {"section": f.section, "title": f.title, "detail": f.detail, "dishes": f.dishes, "venues": f.venues_named,
             "months": f.months, "evidence_date": f.evidence_date, "sources": len(f.source_urls), "basis": f.basis, "kind": f.kind}
            for f in profile.findings.all()
        ],
        "changes": _recent_changes(region),
    }


def _recent_changes(region):
    """Recent market changes from every stored profile for the town still inside its retention window, newest first.

    A newer research prompt can return fewer changes, so earlier profiles still count until they expire."""
    now = timezone.now()
    seen, out = set(), []
    for profile in RegionalProfile.objects.filter(region=region).prefetch_related("findings"):
        if profile.expires_at and profile.expires_at <= now:
            continue
        for f in profile.findings.all():
            if f.section != "recent_change":
                continue
            key = _norm(f.title)
            if key in seen:
                continue
            seen.add(key)
            out.append({"title": f.title, "detail": f.detail, "venues": f.venues_named,
                        "evidence_date": f.evidence_date, "sources": len(f.source_urls)})
    return out


def gather(run):
    competitor_ids = (
        run.tasks.exclude(venue=None).exclude(venue_id=run.subject_id).values_list("venue_id", flat=True).distinct()
    )
    competitors = with_text_reviews(Venue.objects.filter(pk__in=list(competitor_ids)).order_by("name"))
    as_of = timezone.localtime(run.finished_at or run.started_at)
    return {
        "as_of": as_of,
        "city": run.subject.city,
        "venues": [venue_input(run.subject, you=True)] + [venue_input(v) for v in competitors],
        "region": _region_input(run.subject),
        "review_limit": settings.MARKET_DATA["REVIEW_LIMIT"],
        "window_days": settings.MARKET_DATA["REVIEW_WINDOW_DAYS"],
    }


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _ord(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _money(p):
    return f"${p:,.0f}" if float(p).is_integer() else f"${p:,.2f}"


def _signed(x, digits=2):
    sign = "+" if x > 0 else "−" if x < 0 else ""
    return f"{sign}{abs(x):.{digits}f}"


def _host(url):
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


STOP_WORDS = {"restaurant", "steakhouse", "steak", "eatery", "authentic", "at", "mexican", "italian", "japanese", "thai",
              "chinese", "seafood", "grill", "bar", "and", "kitchen", "bistro"}


def _short(name):
    """A compact label: the words before the first descriptor (Restaurant, Steakhouse, Italian...), at most three."""
    words = name.split()
    if words and words[0].lower() == "the" and len(words) > 1:
        words = words[1:]
    kept = []
    for i, w in enumerate(words):
        if i and w.lower().strip(",") in STOP_WORDS:
            break
        kept.append(w)
    return " ".join(kept[:3]) or name


def _is_drink(item):
    return bool(DRINK_WORDS.search(item.get("category") or ""))


def _norm(text):
    return re.sub(r"[^a-z0-9 ]", "", (text or "").lower().replace("&", "and"))


# ---------------------------------------------------------------------------
# Per-venue figures
# ---------------------------------------------------------------------------

ONLINE_HOSTS = {
    "instagram": ("instagram.com",), "facebook": ("facebook.com", "fb.com"), "yelp": ("yelp.com",),
    "tripadvisor": ("tripadvisor.",),
    "booking": ("opentable.com", "resy.com", "exploretock.com", "sevenrooms.com"),
    "ordering": ("toasttab.com", "doordash.com", "grubhub.com", "ubereats.com", "order.online", "chownow.com",
                 "menufy.com", "slicelife.com", "postmates.com", "clover.com", "square.site"),
}
ONLINE_COLS = ["Own site", "Insta", "Face-book", "Yelp", "Trip-advisor", "Booking", "Ordering"]


def _online(venue):
    hosts = [_host(link) for link in venue["search"]]
    own = _host(venue["website"])
    cells = [bool(own) and any(h == own or h.endswith("." + own) or own.endswith("." + h) for h in hosts)]
    for key in ("instagram", "facebook", "yelp", "tripadvisor", "booking", "ordering"):
        cells.append(any(any(h == pat or h.endswith("." + pat) or (pat.endswith(".") and pat in h) for pat in ONLINE_HOSTS[key]) for h in hosts))
    return cells


def _figures(v, start, end, limit):
    recent = [r for r in v["reviews"] if start < r["published_at"] <= end]
    rated = [r["rating"] for r in recent if r["rating"] is not None]
    v["window_reviews"] = recent
    v["rev90"] = len(recent) if v["reviews"] else None  # no saved reviews at all = not collected
    v["capped"] = v["rev90"] is not None and v["rev90"] >= limit
    v["recent"] = round(sum(rated) / len(rated), 2) if len(rated) >= 3 else None
    v["rep_pct"] = (sum(r["responded"] for r in recent) / len(recent)) if recent else None
    v["mom"] = round(v["recent"] - v["rating"], 2) if v["recent"] is not None and v["rating"] is not None else None
    v["mid"] = ((v["price_lo"] + v["price_hi"]) / 2) if v["price_lo"] and v["price_hi"] else None
    v["items"] = len(v["menu"]) if v["menu"] else None
    v["online"] = _online(v) if v["search"] else None
    v["onl"] = sum(v["online"][:5]) if v["online"] else None
    v["short"] = _short(v["name"])


def _rank(venues, key, me):
    have = [v for v in venues if v[key] is not None]
    if me[key] is None:
        return None
    pos = sum(1 for v in have if v[key] > me[key]) + 1
    tied = sum(1 for v in have if v[key] == me[key]) > 1
    return {"pos": pos, "n": len(have), "tied": tied}


# ---------------------------------------------------------------------------
# Price board: dishes matched by name across menus
# ---------------------------------------------------------------------------

DISHES = [
    # key, label, group, name pattern, names to leave out
    ("ribeye", "Ribeye", "Steaks", r"\brib ?eye\b", r"sandwich|dip|bites?|salad|pasta|taco|add\b|cheesesteak|wagyu"),
    ("strip", "NY strip", "Steaks", r"\bstrip(loin)?\b|new york steak|\bny steak", r"pasta|sandwich|salad|add\b|wagyu|chicken"),
    ("filet", "Filet mignon", "Steaks", r"filet mignon|\bfiletto\b|\bbeef tenderloin\b|^filet$", r"&|\band\b|\bwith\b|bites?|sandwich|salad|add\b"),
    ("prime", "Prime rib", "Steaks", r"prime rib", r"dip|sandwich|hash|burger|add\b|bites?"),
    ("salmon", "Salmon entrée", "Mains", r"salmon|salmone",
     r"^add|salad|caesar|benedict|slider|sushi|sashimi|bento|roll|nigiri|&|\band\b|chowder|dip|spread|lox|bagel|insalata|teriyaki bowl|lobster|crab|shrimp|prawn|ni[cç]oise"),
    ("pork_chop", "Pork chop", "Mains", r"pork chop", r"^add|sandwich|kids?"),
    ("steak_frites", "Steak frites", "Mains", r"steak (frites|(and|&) fries)", r"^add|salad|sandwich"),
    ("burger", "Burger", "Casual", r"burger", r"^add|slider|veggie|vegan|impossible|beyond|kids?|chicken|salmon|fish|turkey|patty only"),
    ("calamari", "Calamari", "Starters", r"calamari", r"^add|salad|pasta"),
    ("wedge", "Wedge salad", "Starters", r"\bwedge\b", r"potato|fries|^add"),
    ("house_salad", "House salad", "Starters", r"^(house|dinner|garden|green|side|mixed green|fresh green|bistro) salad$", r"^add"),
    ("onion_rings", "Onion rings", "Starters", r"onion rings", r"^add|burger|sandwich"),
    ("caesar", "Caesar salad", "Starters", r"caesar", r"salmon|chicken|shrimp|prawn|steak|wrap|^add|dressing"),
    ("soup", "Soup of the day", "Starters", r"soup of the day|daily soup|soup du jour|today'?s soup", r"^add"),
    ("chowder", "Clam chowder", "Starters", r"chowder", r"^add|fries"),
    ("shrimp_cocktail", "Shrimp cocktail", "Starters", r"(shrimp|prawn) cocktail", r"^add"),
    ("crab_cakes", "Crab cakes", "Starters", r"crab ?cakes?", r"^add|benedict|sandwich|burger"),
    ("fish_chips", "Fish & chips", "Casual", r"fish (and|&|n'?) ?chips", r"^add|kids?"),
    ("wings", "Wings", "Casual", r"\bwings\b", r"^add"),
    ("nachos", "Nachos", "Casual", r"nachos", r"^add"),
    ("mac", "Mac & cheese", "Casual", r"mac(aroni)? ?(and|&|n'?) ?cheese", r"^add|kids?|side"),
    ("brulee", "Crème brûlée", "Desserts", r"br[uû]l[eé]e", r"^add"),
    ("cheesecake", "Cheesecake", "Desserts", r"cheesecake", r"^add"),
    ("tiramisu", "Tiramisu", "Desserts", r"tiramis[uù]", r"^add"),
]


def _clean(name):
    return re.sub(r"\s*\*+$", "", name.strip())


def _dish_match(items, pattern, exclude):
    found = []
    for item in items or []:
        name = item["name"].strip()
        if item["price"] is None or _is_drink(item) or "add-on" in (item.get("category") or "").lower():
            continue
        if re.search(pattern, name, re.I) and not re.search(exclude, name, re.I):
            found.append(item)
    if not found:
        return None
    return min(found, key=lambda i: (len(i["name"]), i["price"]))  # the plainest name is usually the standard dish


# Generic matching for dishes outside the list above: names reduced to their food words must line up.
NAME_FILLER = {"house", "classic", "homemade", "home", "made", "our", "signature", "fresh", "local", "the", "a", "an", "with",
               "and", "of", "daily", "famous", "original", "traditional", "style", "chef", "chefs", "special", "specialty",
               "n", "or", "in", "on", "served", "choice", "your", "new", "boneless"}
NAME_SYNONYMS = {"prawn": "shrimp", "striploin": "strip", "bleu": "blue", "frite": "fries", "frites": "fries"}
# A word that changes the kind of dish: "black cod" and "black cod tacos" are not the same plate.
DISH_TYPES = {"taco", "sandwich", "burger", "salad", "pasta", "bowl", "wrap", "soup", "dip", "bite", "slider", "roll", "pizza",
              "benedict", "sushi", "sashimi", "nigiri", "kid", "add", "chowder", "cake", "pie", "fries", "curry", "skewer",
              "quesadilla", "burrito", "melt", "sub", "platter", "omelet", "omelette", "scramble", "hash", "chili", "sauce",
              "side", "basket", "cocktail", "flatbread", "poke", "tostada", "nacho", "panini", "risotto", "ravioli", "lasagna",
              "stew", "waffle", "pancake", "toast", "sundae", "shake", "crisp", "cobbler", "lobster", "crab", "shrimp",
              "chicken", "steak", "salmon", "scallop", "oyster", "half", "combo", "trio", "sampler"}
COURSES = [("Starters", r"appeti|starter|small plate|soup|salad|share"), ("Desserts", r"dessert|sweet"),
           ("Sides", r"\bsides?\b"), ("Casual", r"sandwich|burger|special|pub|lunch"), ("Mains", r"")]


def _food_words(name, venue):
    text = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    text = re.sub(r"\(.*?\)", " ", text)
    venue_words = re.sub(r"[^a-z' ]", " ", venue["name"].lower()).split()
    if venue_words:  # "Max Dale's Salad", "Cask & Cleaver Caesar": the restaurant's own name isn't a food word
        lead = r"\W+".join(re.escape(w) for w in venue_words[:2])
        text = re.sub(rf"^{lead}\b", " ", re.sub(r"[^a-z' ]", " ", text).strip())
    words = []
    for word in re.sub(r"[^a-z' ]", " ", text).split():
        if word.endswith("'s") or word in NAME_FILLER or len(word) < 2:  # possessives are people: "Debbie's soup"
            continue
        word = word.strip("'")
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("es") and len(word) > 3 and word[-3] in "sxz":
            word = word[:-2]
        elif word.endswith("s") and not word.endswith("ss") and word not in ("fries", "frites"):
            word = word[:-1]
        words.append(NAME_SYNONYMS.get(word, word))
    return frozenset(words)


def _same_dish(mine, theirs):
    if not mine or not theirs:
        return False
    if mine <= DISH_TYPES:  # a bare "Salad" only matches a bare "Salad"
        return mine == theirs
    if mine <= theirs:
        extra = theirs - mine
        return len(extra) <= 2 and not extra & DISH_TYPES
    if theirs <= mine and len(theirs) >= 2:
        extra = mine - theirs
        return len(extra) <= 1 and not extra & DISH_TYPES
    return False


def _priced_food(menu):
    return [i for i in menu or [] if i["price"] is not None and not _is_drink(i)
            and "add" not in (i.get("category") or "").lower().split() and not i["name"].lower().startswith("add ")
            and "add-on" not in (i.get("category") or "").lower()]


def _course(item):
    category = (item.get("category") or "").lower()
    return next(name for name, pattern in COURSES if re.search(pattern, category))


def _board_row(key, label, group, me, mine, rivals):
    med = median(h["price"] for _, h in rivals)
    gap = (mine["price"] - med) / med if med else 0
    everyone = sorted([(me, mine)] + rivals, key=lambda pair: -pair[1]["price"])
    top = everyone[0][1]["price"] or 1
    place = next(i for i, (v, _) in enumerate(everyone) if v is me) + 1
    n = len(everyone)
    standing = "Most expensive" if place == 1 else "Cheapest" if place == n else f"{_ord(place)} most expensive"
    g = max(-0.5, min(0.5, gap))
    even = abs(gap) <= 0.05
    return {
        "key": key, "label": label, "group": group, "you": _money(mine["price"]), "you_price": mine["price"], "gap_value": gap,
        "median": med, "n_rivals": len(rivals),
        "gap": "even" if even else ("+" if gap > 0 else "−") + f"{round(abs(gap) * 100)}%",
        "left": 50 + g * 100 if g < 0 else 50, "w": max(abs(g) * 100, 0.6),
        "color": "#c9cfd2" if even else GREEN if g < 0 else ORANGE,
        "text": GREY if even else GREEN if g < 0 else OTEXT,
        "punch": f"{standing} of {n} · rivals' middle price {_money(round(med, 2))}",
        "rows": [
            {"name": v["short"], "item": _clean(item["name"]), "price": _money(item["price"]), "w": item["price"] / top * 100,
             "bg": ORANGE if v is me else "#c9cfd2", "color": "#ffffff" if v is me else "#111416", "you": v is me}
            for v, item in everyone
        ],
    }


def _price_board(venues, me):
    """Every priced dish on your menu that a rival also sells: the curated list first, then name matching for the rest."""
    rows, used = [], set()
    others = [v for v in venues if v is not me]
    for key, label, group, pattern, exclude in DISHES:
        mine = _dish_match(me["menu"], pattern, exclude)
        if mine is None:
            continue
        rivals = [(v, hit) for v in others if (hit := _dish_match(v["menu"], pattern, exclude))]
        if rivals:
            used.add(id(mine))
            rows.append(_board_row(key, label, group, me, mine, rivals))
    food = _priced_food(me["menu"])
    rival_food = [(v, [(item, _food_words(item["name"], v)) for item in _priced_food(v["menu"])]) for v in others]
    unmatched = []
    for index, mine in enumerate(food):
        if id(mine) in used:
            continue
        words = _food_words(mine["name"], me)
        rivals = []
        for v, items in rival_food:
            hits = [item for item, theirs in items if _same_dish(words, theirs)]
            if hits:
                rivals.append((v, min(hits, key=lambda i: (len(i["name"]), i["price"]))))
        if rivals:
            rows.append(_board_row(f"m{index}", _clean(mine["name"]), _course(mine), me, mine, rivals))
        else:
            unmatched.append(_clean(mine["name"]))
    rows.sort(key=lambda r: r["gap_value"])
    unpriced = [_clean(i["name"]) for i in me["menu"] or [] if i["price"] is None and not _is_drink(i)
                and not i["name"].lower().startswith("add ")]
    return rows, {"priced": len(food), "unmatched": unmatched, "unpriced": unpriced}


def _board_conclusion(board):
    """One sentence: courses priced under or over rivals (2+ dishes, middle gap past 10%), then the biggest markups."""
    groups = {}
    for row in board:
        groups.setdefault(row["group"], []).append(row["gap_value"])
    low = [g for g, gaps in groups.items() if len(gaps) >= 2 and median(gaps) < -0.1]
    high = [g for g, gaps in groups.items() if len(gaps) >= 2 and median(gaps) > 0.1]
    def join(words):
        return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    def pct(gaps):
        return f"{round(abs(median(gaps)) * 100)}%"
    parts = []
    if low:
        parts.append(f"Your {join([g.lower() for g in low])} {'is' if len(low) == 1 and not low[0].endswith('s') else 'are'} priced under rivals"
                     + (f" (typically {pct(groups[low[0]])} less)" if len(low) == 1 else ""))
    if high:
        parts.append(f"your {join([g.lower() for g in high])} run above them" + (f" (typically {pct(groups[high[0]])} more)" if len(high) == 1 else ""))
    marked_up = [r for r in sorted(board, key=lambda r: -r["gap_value"]) if r["gap_value"] > 0.2 and r["group"] not in high][:2]
    if marked_up:
        floor = min(round(r["gap_value"] * 100) for r in marked_up) // 10 * 10
        parts.append(f"{join([r['label'].lower() for r in marked_up])} {'sits' if len(marked_up) == 1 else 'sit'} {floor}%+ above")
    if not parts:
        gaps = [row["gap_value"] for row in board]
        middle = median(gaps)
        if abs(middle) > 0.1:
            return f"Across the {len(gaps)} dishes you share with rivals, you're typically {round(abs(middle) * 100)}% {'cheaper' if middle < 0 else 'pricier'}."
        return "Your prices sit in line with rivals across the menu."
    sentence = parts[0] + ("" if len(parts) == 1 else ", but " + " and ".join(parts[1:]) if parts[0].startswith("Your") else "; ".join(parts[1:]))
    return sentence[0].upper() + sentence[1:] + "."


# ---------------------------------------------------------------------------
# Review topics (keyword preview)
# ---------------------------------------------------------------------------

THEMES = [
    ("Service", r"\bserv(er|ice|ed)\b|\bstaff\b|waiter|waitress|bartender|host(ess)?\b|attentive"),
    ("Drinks", r"cocktail|\bdrinks?\b|\bwine\b|martini|\bbeer\b|bourbon|whiske?y|margarita"),
    ("Atmosphere", r"atmosphere|ambian|\bdecor\b|\bcozy\b|\bvibe\b|\bmusic\b|\bloud\b|\bnoisy\b"),
    ("Value", r"\bprices?\b|\bvalue\b|expensive|\bworth\b|overpriced|pricey|\bcheap\b|affordable"),
    ("Waits", r"\bwait(ed|ing)?\b|\bslow\b|took forever|reservation|\bbusy\b"),
    ("Occasions", r"birthday|anniversary|celebrat|date night|graduation|special occasion"),
]


MIN_REVIEWS_TO_COMPARE = 5  # fewer recent reviews than this is an anecdote, not a comparison


def _talk(me, rivals):
    rival_reviews = [r for v in rivals for r in v["window_reviews"]]
    mine = me["window_reviews"]
    if not mine or not rival_reviews:
        return None
    rows = []
    for theme, pattern in THEMES:
        y = [r for r in mine if re.search(pattern, r["text"] or "", re.I)]
        t = [r for r in rival_reviews if re.search(pattern, r["text"] or "", re.I)]
        you, them = len(y) / len(mine), len(t) / len(rival_reviews)
        ys = [r["rating"] for r in y if r["rating"] is not None]
        ts = [r["rating"] for r in t if r["rating"] is not None]
        rows.append({
            "theme": theme, "you": f"{round(you * 100)}%", "them": f"{round(them * 100)}%", "you_share": you, "them_share": them,
            "you_stars": sum(ys) / len(ys) if len(ys) >= 3 else None, "them_stars": sum(ts) / len(ts) if len(ts) >= 5 else None,
            "you_w": min(100, you * 100 / 0.6), "them_w": min(100, them * 100 / 0.6), "diff": them - you,
            "stars": "Stars when mentioned: you " + (f"{sum(ys) / len(ys):.1f}★" if len(ys) >= 3 else "too few")
                     + " · rivals " + (f"{sum(ts) / len(ts):.1f}★" if ts else "—"),
        })
    widest = max(rows, key=lambda r: abs(r["diff"]))
    if len(mine) < MIN_REVIEWS_TO_COMPARE:
        top = max(rows, key=lambda r: r["them_share"])
        punch = (f"You have only {len(mine)} review{'s' if len(mine) != 1 else ''} from the last 90 days, too few to compare topics. "
                 f"Rivals' guests mention {top['theme'].lower()} most ({top['them']}).")
    elif widest["diff"] > 0:
        punch = f"Rivals' guests bring up {widest['theme'].lower()} more often than yours."
    else:
        punch = f"Your guests bring up {widest['theme'].lower()} more often than rivals' guests do."
    rated = [r["rating"] for r in rival_reviews if r["rating"] is not None]
    return {"rows": rows, "punch": punch, "you_n": len(mine), "them_n": len(rival_reviews),
            "them_avg": sum(rated) / len(rated) if rated else None}


# ---------------------------------------------------------------------------
# Local foods & dining trends board
# ---------------------------------------------------------------------------

GENERIC_TERMS = {"produce", "vegetables", "entrées", "entrees", "salads", "seafood", "bread", "food", "dishes", "cuisine",
                 "sandwiches", "sandwich", "desserts", "dessert", "items", "options", "fare", "meals", "drinks", "cocktails",
                 "beer", "beers", "wine", "wines", "coffee"}
SIGNATURE_SECTIONS = {"identity", "local_ingredient", "seasonal"}  # the area's own foods, not one venue's favorites

# Word-list fallback for menus not yet tagged by AI (menu_tags.TAGS keys): (pattern for the dish name, pattern for the
# description and listed ingredients or None, whether the menu section counts). Most read the name only, so a miso
# glaze on a side doesn't make a menu "global". The name pattern also counts guest mentions in reviews.
TREND_WORDS = {
    "wood_fired": (r"wood[- ]?fired|wood[- ]?grilled|smoked|smokehouse|\balder\b|cedar[- ]?plank|mesquite|hickory|barbecue|\bbbq\b|brisket",
                   r"wood[- ]?fired|wood[- ]?grilled|smokehouse|\balder\b|cedar[- ]?plank|mesquite|hickory|house[- ]smoked", False),
    "shellfish": (r"oyster(?! mushroom)|\bclams?\b|mussel|\bcrab\b|dungeness|scallop|geoduck|shellfish|\bshrimp\b|prawn",
                  r"oysters?(?! mushroom)|\bclams?\b|mussels|dungeness|scallops|geoduck", False),
    "comfort_food": (r"mac(aroni)? ?(and|&|n'?) ?cheese|pot pie|meatloaf|chicken[- ]fried|fried chicken|shepherd'?s pie|cottage pie|pot roast|"
                     r"dumplings|grilled cheese|biscuits (and|&) gravy|\bchil[il]i\b|poutine|casserole|chicken (and|&) waffles|comfort food", None, False),
    "farm_seasonal": (r"\bfarms?\b|seasonal|harvest|heirloom|organic|foraged", r"\bfarms?\b|seasonal|heirloom|organic|foraged", False),
    "global_flavors": (r"gochuj|kimchi|korean|\bthai\b|curry|\bbao\b|banh mi|harissa|chimichurri|\bmiso\b|birria|tikka|shawarma|"
                       r"poke\b|ramen|bulgogi|katsu|furikake|yuzu|sambal", None, False),
    "plant_based": (r"vegan|vegetarian|plant[- ]based|impossible|beyond|\btofu\b|falafel|\(veg\)|\bveggie\b", r"\bvegan\b", False),
    "gluten_free": (r"gluten[- ]free|\(gf\)|\bgf\b", r"gluten[- ]free|\bgf\b|celiac", False),
    "brunch": (r"brunch|benedict|french toast|pancake|waffle(?! fries)|omelet|breakfast", None, True),
    "shareable": (r"shareable|for the table|to share|sharing|platter|charcuterie|\bboard\b", None, False),
    "happy_hour": (r"happy hour", None, True),
    "kids": (r"\bkids?\b|children", None, True),
    "spicy": (r"\bspicy\b|\bhot\b|jalape|habanero|ghost pepper|nashville", r"\bspicy\b", False),
    "scratch_made": (r"house[- ]?made|homemade|scratch|made in[- ]house", r"house[- ]?made|homemade|scratch[- ]made|made in[- ]house", False),
}

# Google listing flags that also answer a trend, for menus that don't list it (e.g. a kids' menu handed out at the table).
GOOGLE_FLAGS = {"kids": "menuForChildren", "brunch": "servesBrunch", "plant_based": "servesVegetarianFood"}
GOOGLE_SAYS = "Google listing says yes"


def _term_pattern(term):
    stem = term[:-3] + "(y|ies)" if term.endswith("ies") else term.rstrip("s")
    return rf"\b{stem}"  # no closing boundary, so Italian "salmone" counts as salmon


def _terms_pattern(terms):
    return "|".join(rf"\b{re.escape(t)}" for t in sorted(set(terms), key=len, reverse=True))


def _place_words(region):
    words = {region["city"].lower()} | {t.lower() for t in region["trade_area"]}
    text = " ".join([region["summary"]] + [f["title"] + " " + f["detail"] for f in region["findings"]])
    words |= {m.lower() for m in re.findall(r"\b([A-Z][a-z]+) (?:County|Valley)\b", text)}
    return sorted(words)


def _item_matches(item, col, tagged):
    if col.get("tag") and tagged:
        return col["tag"] in (item.get("tags") or [])
    if re.search(col["name"], item["name"], re.I):
        return True
    if col["text"] and re.search(col["text"], " ".join([item.get("description") or ""] + list(item.get("ingredients") or [])), re.I):
        return True
    return col["section"] and bool(re.search(col["name"], item.get("category") or "", re.I))


def _local_columns(region):
    """Local-research columns: the profile's sourced interests when it has them, else each finding's lead dish."""
    places = _place_words(region)
    place = r"\blocal(ly)?\b|" + "|".join(rf"\b{re.escape(p)}\b" for p in places)
    columns = [{"label": "Local / place name", "group": "local", "name": place, "text": place, "section": False, "review": None}]
    interests = [f for f in region["findings"] if f["section"] == "local_interest" and f["basis"] == "sourced" and f["dishes"]]
    if interests:
        for f in interests:
            pattern = _terms_pattern(f["dishes"])
            columns.append({"label": f["title"], "group": "local", "name": pattern, "text": pattern, "section": False, "review": pattern,
                            "why": f["detail"]})
        return columns
    seen = set()
    for f in region["findings"]:
        if f["section"] not in SIGNATURE_SECTIONS or f["basis"] != "sourced":
            continue
        for dish in f["dishes"][:1]:  # the lead dish; the rest are usually sides
            term = dish.lower().split()[-1]
            key = term.rstrip("s")
            if term in GENERIC_TERMS or len(term) < 4 or key in seen:
                continue
            seen.add(key)
            pattern = _term_pattern(term)
            columns.append({"label": term.capitalize(), "group": "local", "name": pattern, "text": pattern, "section": False, "review": pattern,
                            "why": f["title"]})
    return columns


def _interest_columns(region):
    columns = _local_columns(region) if region else []
    for key, (label, why) in TAGS.items():
        name, text, section = TREND_WORDS[key]
        columns.append({"label": label, "group": "trend", "tag": key, "name": name, "text": text, "section": section, "review": name, "why": why})
    return columns


def _signatures(venues, me, region):
    readable = [v for v in venues if v["menu"]]
    if not readable:
        return None
    reviews = [r for v in venues for r in v["window_reviews"]]
    columns = []
    for col in _interest_columns(region):
        hits = {}
        for v in readable:
            names = [_clean(i["name"]) for i in v["menu"] if not _is_drink(i) and _item_matches(i, col, v.get("tagged"))]
            flag = GOOGLE_FLAGS.get(col.get("tag"))
            if not names and flag and (v.get("attributes") or {}).get(flag):
                names = [GOOGLE_SAYS]
            hits[v["id"]] = list(dict.fromkeys(names))
        served = sum(1 for names in hits.values() if names)
        mentions = sum(1 for r in reviews if col["review"] and re.search(col["review"], r["text"] or "", re.I))
        if served < 2 and not (col["group"] == "local" and mentions):
            continue  # nothing to compare (a local food guests talk about stays, even if few serve it)
        rivals = sum(1 for v in readable if not v["you"] and hits[v["id"]])
        columns.append({**col, "hits": hits, "rivals": rivals, "mine": bool(hits.get(me["id"])), "mentions": mentions})
    if not columns:
        return None
    columns.sort(key=lambda c: (c["group"] != "local", -c["rivals"]))  # area foods first, most widely served first
    n_rivals = sum(1 for v in readable if not v["you"])
    gap_at = max(2, n_rivals // 3)  # a gap when at least a third of rivals offer it
    rows = []
    for v in venues:
        cells = []
        for col in columns:
            if not v["menu"]:
                cells.append({"mark": "·", "bg": "#f8f9f9", "color": "#c3c9cb", "title": "Menu not read", "gap": False})
                continue
            names = col["hits"][v["id"]]
            if names:
                cells.append({"mark": "✓" if names == [GOOGLE_SAYS] else len(names), "bg": ORANGE if v["you"] else "#111416",
                              "color": "#ffffff", "title": " · ".join(names[:8]), "gap": False})
            else:
                cells.append({"mark": "", "bg": "#fff1ec" if v["you"] else "#f3f4f4", "color": OTEXT, "title": "None found",
                              "gap": v["you"] and col["rivals"] >= gap_at})
        rows.append({"name": v["short"], "you": v["you"], "cells": cells})
    peak = max([c["mentions"] for c in columns] + [1])
    mention_cells = [{"n": c["mentions"] or "", "alpha": round(0.15 + 0.85 * c["mentions"] / peak, 2) if c["mentions"] else 0} for c in columns]
    missing = [c for c in columns if not c["mine"] and c["rivals"] >= gap_at]
    demand = sorted([c for c in columns if not c["mine"] and c["mentions"] >= 5], key=lambda c: -c["mentions"])
    parts = []
    if missing:
        parts.append("Rivals offer what you don't: " + ", ".join(c["label"].lower() for c in missing[:5]) + ".")
    if demand:
        top = demand[0]
        parts.append(f"Guests bring up {top['label'].lower()} in {top['mentions']} reviews; it's not on your menu.")
    tagged = sum(1 for v in readable if v.get("tagged"))
    return {
        "columns": [{"label": c["label"], "group": c["group"], "why": c.get("why", "")} for c in columns],
        "rows": rows, "mentions": mention_cells, "review_count": len(reviews),
        "punch": " ".join(parts) or "You cover every local food and trend your rivals do.",
        "unread": [v["short"] for v in venues if not v["menu"]], "gap_at": gap_at,
        "tagged": tagged, "readable": len(readable),
        "interests": any(f["section"] == "local_interest" for f in region["findings"]) if region else False,
        "gaps": [{"label": c["label"], "group": c["group"], "rivals": c["rivals"], "n_rivals": n_rivals, "mentions": c["mentions"],
                  "examples": [name for v in readable if not v["you"] for name in c["hits"][v["id"]] if name != GOOGLE_SAYS][:3]}
                 for c in columns if not c["mine"] and (c["rivals"] >= gap_at or c["mentions"] >= 5)],
    }


# ---------------------------------------------------------------------------
# Building the page
# ---------------------------------------------------------------------------

LEAGUE_COLS = [("rating", "Rating"), ("count", "All reviews"), ("rev90", "New · 90d"), ("recent", "Stars · 90d"),
               ("mom", "Momentum"), ("mid", "Price/pp"), ("items", "Menu items"), ("onl", "Found online")]


def _league(venues, sort):
    keys = dict(LEAGUE_COLS)
    sort = sort if sort in keys else "rating"
    ordered = sorted(venues, key=lambda v: (v[sort] is None, -(v[sort] or 0)))
    rows, pos, prev = [], 0, object()
    for i, v in enumerate(ordered):
        if v[sort] != prev:
            pos = i + 1
        prev = v[sort]
        rows.append({
            "pos": "—" if v[sort] is None else pos, "name": v["name"], "you": v["you"],
            "rating": f"{v['rating']:.1f}★" if v["rating"] is not None else "—",
            "count": f"{v['count']:,}" if v["count"] is not None else "—",
            "rev90": "—" if v["rev90"] is None else (f"{v['rev90']}+" if v["capped"] else v["rev90"]),
            "recent": f"{v['recent']:.2f}" if v["recent"] is not None else "—",
            "mom": _signed(v["mom"]) if v["mom"] is not None else "—",
            "mom_color": "#8a9296" if v["mom"] is None else GREEN if v["mom"] > 0.05 else OTEXT if v["mom"] < -0.05 else GREY,
            "price": f"${v['price_lo']}–{v['price_hi']}" if v["price_lo"] and v["price_hi"] else (f"${v['price_lo']}+" if v["price_lo"] else "—"),
            "items": v["items"] if v["items"] is not None else "—",
            "dots": ["#111416" if x else "#e4e7e7" for x in v["online"][:5]] if v["online"] else [],
            "online": f"{v['onl']}/5" if v["onl"] is not None else "—",
        })
    heads = [{"key": k, "label": label, "on": k == sort} for k, label in LEAGUE_COLS]
    return heads, rows


def _social(venues, me):
    cols = [("instagram", "Insta"), ("facebook", "Face-book"), ("tiktok", "TikTok"), ("youtube", "YouTube"), ("x", "X")]
    rows = []
    for v in venues:
        found = {}
        for platform, source in v["social"]:
            if found.get(platform) != "website":
                found[platform] = source
        cells = []
        for key, _ in cols:
            c = ORANGE if v["you"] else "#111416"
            src = found.get(key)
            if src == "website":
                cells.append({"mark": "✓", "bg": c, "border": c, "color": "#ffffff"})
            elif src:
                cells.append({"mark": "✓", "bg": "#ffffff", "border": c, "color": c})
            else:
                cells.append({"mark": "", "bg": "#f8f9f9", "border": "#f8f9f9", "color": "#111416"})
        online = v["online"]
        search = [online[0], online[5], online[6]] if online else [None, None, None]
        searched = []
        for hit in search:
            c = ORANGE if v["you"] else "#111416"
            if hit is None:
                searched.append({"mark": "–", "bg": "#f8f9f9", "border": "#f8f9f9", "color": "#8a9296"})
            elif hit:
                searched.append({"mark": "✓", "bg": "#ffffff", "border": c, "color": c})
            else:
                searched.append({"mark": "", "bg": "#f8f9f9", "border": "#f8f9f9", "color": "#111416"})
        cells = searched[:1] + cells + searched[1:]
        rows.append({"name": v["short"], "you": v["you"], "cells": cells, "found": found})
    n = len(venues)
    insta = sum(1 for r in rows if "instagram" in r["found"])
    tiktok = sum(1 for r in rows if "tiktok" in r["found"])
    mine = [label for key, label in cols if key in rows[0]["found"]]
    names = {"Insta": "Instagram", "Face-book": "Facebook"}
    if mine:
        punch = "You're on " + ", ".join(names.get(m, m) for m in mine) + f". {insta} of {n} have Instagram; {tiktok} have TikTok."
    else:
        punch = f"We found no social accounts for you. {insta} of {n} have Instagram."
    if me["online"] is not None and not me["online"][0]:
        punch = "Your website isn't on page one when people Google your name. " + punch
    none = [r["name"] for r in rows if not r["found"]]
    return {"cols": ["Site on Google"] + [label for _, label in cols] + ["Booking", "Ordering"],
            "rows": rows, "punch": punch, "none": none}


def _matches_venue(name, venues):
    target = _norm(name).split()[:2]
    for v in venues:
        if target and _norm(v["name"]).split()[:2] == target:
            return v
    return None


def _moves(region, venues, me):
    if not region:
        return None
    rows = []
    changes = region.get("changes")
    if changes is None:
        changes = [f for f in region["findings"] if f["section"] == "recent_change"]
    for f in changes:
        rival = next((v for name in f["venues"] for v in [_matches_venue(name, venues)] if v and not v["you"]), None)
        closing = bool(re.search(r"\bclos(ed|es|ing|ure)\b", f["title"], re.I))
        detail = f["detail"]
        if rival and rival["rev90"] is not None and me["rev90"] is not None:
            detail = (f"{detail} {rival['short']}: {rival['count']:,} Google reviews, {rival['rev90']} in the last 90 days "
                      f"(you: {me['rev90']}).") if rival["count"] else detail
        rows.append({"title": f["title"], "detail": detail, "when": f["evidence_date"] or "Date not given",
                     "sources": f["sources"], "dot": ORANGE if rival else GREY if closing else GREEN, "rival": bool(rival)})
    return rows or None


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0


# ---------------------------------------------------------------------------
# One-sentence conclusions for charts that had none
# ---------------------------------------------------------------------------

def _place(venues, me, key):
    ranked = sorted([v for v in venues if v[key] is not None], key=lambda v: -v[key])
    if me[key] is None:
        return None, len(ranked)
    return 1 + sum(1 for v in ranked if v[key] > me[key]), len(ranked)


def _league_punch(venues, me):
    rating, n = _place(venues, me, "rating")
    fresh, m = _place(venues, me, "rev90")
    if rating is None:
        return ""
    text = f"You rank {_ord(rating)} of {n} on Google rating"
    if fresh is not None:
        text += f" and {_ord(fresh)} of {m} on new reviews in 90 days"
    top = max([v["rev90"] for v in venues if v["rev90"] is not None], default=None)
    leaders = [v for v in venues if v["rev90"] == top and not v["you"]]
    if leaders and me["rev90"] is not None and top > me["rev90"]:
        names = " and ".join(v["short"] for v in leaders[:2]) + (f" and {len(leaders) - 2} more" if len(leaders) > 2 else "")
        plus = "+" if any(v["capped"] for v in leaders) else ""
        text += f"; {names} {'lead' if len(leaders) > 1 else 'leads'} with {top}{plus} to your {me['rev90']}"
    return text + "."


def _moves_punch(moves):
    rival = sum(1 for m in moves if m["rival"])
    text = f"Local research found {len(moves)} recent change{'s' if len(moves) != 1 else ''} in the market"
    return text + (f"; {rival} involve{'s' if rival == 1 else ''} restaurants on this scorecard." if rival else ", none at restaurants on this scorecard.")


IMPACT = {"High": 3, "Medium": 2, "Low": 1}
EASE = {"Easy": 2, "Medium": 1, "Harder": 0}
THEME_ACTIONS = {
    "Service": "Feature your team in posts and ask happy guests to mention service in their reviews.",
    "Drinks": "Promote your bar: post your cocktail list and a weekly drink feature.",
    "Atmosphere": "Show your room: post photos of the dining room and bar at dinner time.",
    "Value": "Promote one clear value item (a set menu or happy hour) where guests will see it.",
    "Waits": "Make it easy to book: put a reservation link on Google and your site, and say you take walk-ins if you do.",
    "Occasions": "Market birthdays and anniversaries: a dessert or note for celebrations, mentioned when people book.",
}


def _lower(label):
    return " ".join(w if w.isupper() else w.lower() for w in label.split())


def _join(words):
    words = list(words)
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _menu_gap_action(signatures):
    gaps = (signatures or {}).get("gaps") or []
    if not gaps:
        return None
    gap = max(gaps, key=lambda g: g["rivals"] / max(1, g["n_rivals"]) + g["mentions"] / 20)
    evidence = f"{gap['rivals']} of {gap['n_rivals']} rivals have it on their menu"
    if gap["mentions"]:
        evidence += f"; guests mention it in {gap['mentions']} reviews (last 90 days)"
    if gap["label"].startswith("Local"):
        return {"area": "Menu", "title": "Name local farms and places on your menu",
                "impact": "Medium", "impact_why": "Rivals use local names to stand out; you don't yet.",
                "evidence": evidence + ".", "difficulty": "Easy",
                "next": "Add the farm or place name to two or three dishes you already source locally."}
    examples = f" Rivals sell: {_join(gap['examples'])}." if gap["examples"] else ""
    return {"area": "Menu", "title": f"Add or promote two {gap['label'].lower()} dishes",
            "impact": "High" if gap["mentions"] >= 5 or gap["rivals"] * 2 >= gap["n_rivals"] else "Medium",
            "impact_why": "A category rivals sell and guests already talk about." if gap["mentions"] else "A category most rivals sell and you don't.",
            "evidence": evidence + "." + examples, "difficulty": "Medium",
            "next": f"Run two {gap['label'].lower()} specials for two weeks and track how often they sell."}


def _pricing_action(board):
    low = sorted([r for r in board if r["gap_value"] < -0.15 and r["n_rivals"] >= 2], key=lambda r: r["you_price"] - r["median"])[:2]
    high = sorted([r for r in board if r["gap_value"] > 0.25], key=lambda r: -r["gap_value"])[:2]
    if not low and not high:
        return None
    parts, evidence, steps = [], [], []
    if low:
        parts.append("raise " + _join(_lower(r["label"]) for r in low))
        evidence += [f"{r['label']} {r['you']} vs rivals' middle {_money(round(r['median'], 2))}" for r in low]
        steps.append(f"Raise {_join(r['label'].lower() for r in low)} by about half the gap and watch orders for a month.")
    if high:
        parts.append("review " + _join(_lower(r["label"]) for r in high))
        evidence += [f"{r['label']} {r['you']} vs {_money(round(r['median'], 2))}" for r in high]
        steps.append(f"Check portion and description on {_join(r['label'].lower() for r in high)}; trim the price or say what makes it worth more.")
    title = "Reprice: " + "; ".join(parts)
    why = ("At the rivals' middle price: " + ", ".join(f"{_money(round(r['median'] - r['you_price'], 2))} more per {_lower(r['label'])}" for r in low) + "."
           if low else "Outlier prices are the ones guests notice.")
    return {"area": "Prices", "title": title[0].upper() + title[1:], "impact": "High" if low else "Medium", "impact_why": why,
            "evidence": "; ".join(evidence) + ".", "difficulty": "Easy", "next": " ".join(steps)}


def _complaint_action(talk):
    if not talk or talk["them_avg"] is None:
        return None
    weak = [r for r in talk["rows"] if r["them_stars"] is not None and r["them_share"] >= 0.05 and r["them_stars"] <= talk["them_avg"] - 0.3]
    if not weak:
        return None
    row = min(weak, key=lambda r: r["them_stars"] - talk["them_avg"])
    ours = f" Your guests who mention it give {row['you_stars']:.1f}★." if row["you_stars"] is not None else ""
    return {"area": "Guests", "title": f"Win on {row['theme'].lower()}: it's a sore spot in rivals' reviews",
            "impact": "Medium", "impact_why": "Guests unhappy elsewhere are looking for a better option.",
            "evidence": f"{row['them']} of rivals' recent reviews mention {row['theme'].lower()}, at {row['them_stars']:.1f}★ "
                        f"against their {talk['them_avg']:.1f}★ average.{ours}",
            "difficulty": "Easy", "next": THEME_ACTIONS[row["theme"]]}


def _visibility_action(me):
    if me["online"] is None or me["online"][0]:
        return None
    return {"area": "Online", "title": "Get your website onto page one when people Google your name",
            "impact": "High", "impact_why": "People searching your name are close to booking.",
            "evidence": f"A Google search for your name shows {me['onl']} of 5 profiles we check; your own site isn't one of them.",
            "difficulty": "Easy", "next": "Check the website link on your Google Business Profile, and make sure your site's page title has your name and town."}


def _reviews_action(me, venues):
    rivals = [v for v in venues if not v["you"] and v["rev90"]]
    if not rivals or me["rev90"] is None:
        return None
    top = max(rivals, key=lambda v: v["rev90"])
    replies = me["rep_pct"]
    if top["rev90"] < 1.5 * max(1, me["rev90"]) and (replies is None or replies >= 0.5):
        return None
    evidence = f"{top['short']} got {top['rev90']}{'+' if top['capped'] else ''} new Google reviews in 90 days; you got {me['rev90']}."
    if replies is not None:
        evidence += f" You replied to {round(replies * 100)}% of yours."
    return {"area": "Reviews", "title": "Ask more guests for Google reviews" + ("" if replies is not None and replies >= 0.8 else ", and reply to them"),
            "impact": "High" if top["rev90"] >= 2 * max(1, me["rev90"]) else "Medium",
            "impact_why": "Recent reviews are what people read before choosing.",
            "evidence": evidence, "difficulty": "Easy",
            "next": "Put a review QR code on the check presenter" + (
                " and keep replying the way you do." if replies is not None and replies >= 0.8 else " and reply to every new review within a week.")}


def _hours_action(me, venues):
    days = [d for d in range(7) if me["hours"][d]]
    if not days:
        return None
    later = []
    for d in days:
        close = me["hours"][d][-1][1]
        later.append(sum(1 for v in venues if not v["you"] and v["hours"][d] and v["hours"][d][-1][1] > close))
    rivals = sum(1 for v in venues if not v["you"] and any(v["hours"]))
    worst = max(later)
    if not rivals or worst * 2 < rivals:
        return None
    return {"area": "Hours", "title": "Test a later close on your busiest night",
            "impact": "Medium", "impact_why": "Late diners in town are going elsewhere.",
            "evidence": f"On some nights {worst} of {rivals} rivals are still open after you close.",
            "difficulty": "Harder", "next": "Try staying open an hour later one night a week for a month, with the bar menu only."}


def _actions(me, venues, board, signatures, talk):
    found = [a for a in (_menu_gap_action(signatures), _pricing_action(board), _complaint_action(talk),
                         _visibility_action(me), _reviews_action(me, venues), _hours_action(me, venues)) if a]
    found.sort(key=lambda a: -(IMPACT[a["impact"]] * 2 + EASE[a["difficulty"]]))
    for i, a in enumerate(found, 1):
        a["n"] = i
    return found


def build(data, sort="rating"):
    venues = data["venues"]
    me = venues[0]
    end = data["as_of"]
    start = end - timedelta(days=data["window_days"])
    for v in venues:
        _figures(v, start, end, data["review_limit"])
    rivals = venues[1:]
    board, board_cover = _price_board(venues, me)
    signatures = _signatures(venues, me, data.get("region"))
    talk = _talk(me, rivals)
    moves = _moves(data.get("region"), venues, me)
    heads, league = _league(venues, sort)
    region = data.get("region")
    capped = [v["short"] for v in venues if v["capped"]]
    no_reviews = [v["short"] for v in venues if v["rev90"] is None]
    no_menu = [v["short"] for v in venues if not v["menu"]]
    cheaper = sum(1 for r in board if r["gap_value"] < -0.05)
    pricier = [r for r in board if r["gap_value"] > 0.05]
    return {
        "as_of": end, "city": data["city"], "subject": me["name"], "rival_count": len(rivals),
        "has_region": bool(region),
        "league_heads": heads, "league": league,
        "board": board, "board_cover": board_cover,
        "board_punch": _board_conclusion(board) if board else "",
        "board_count": (f"Cheaper on {cheaper} of {len(board)} shared dishes"
                        + (f", pricier on {len(pricier)}" if pricier else "") + ".") if board else "",
        "league_punch": _league_punch(venues, me),
        "talk": talk,
        "online_cols": ONLINE_COLS,
        "online_rows": [{"name": v["short"], "you": v["you"],
                         "cells": [{"on": x, "bg": (ORANGE if v["you"] else "#111416") if x else ("#ffe3da" if v["you"] else "#f1f3f3")} for x in v["online"]]}
                        for v in sorted([v for v in venues if v["online"]], key=lambda v: (not v["you"], -sum(v["online"])))],
        "online_punch": ("Search your name: your own website isn't on page one." if me["online"] and not me["online"][0]
                         else "Search your name: your website shows on page one." if me["online"] else ""),
        "signatures": signatures,
        "actions": _actions(me, venues, board, signatures, talk),
        "moves": moves, "moves_punch": _moves_punch(moves) if moves else "",
        "social": _social(venues, me),
        "notes": {"capped": capped, "no_reviews": no_reviews, "no_menu": no_menu,
                  "review_limit": data["review_limit"], "window_days": data["window_days"],
                  "you_n": me["rev90"] or 0},
    }


def scorecard_for(restaurant, sort="rating"):
    run = latest_run(restaurant)
    if run is None:
        return None
    card = build(gather(run), sort=sort)
    card["run"] = run
    return card
