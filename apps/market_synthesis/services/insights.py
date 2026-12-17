"""Code-calculated tables added to the data pack: a review timeline per venue, and what the review analysis already read
(per-venue topic mix, dish praise and complaints, repeated requests, occasions, and ingredients praised at rivals that the subject's menu lacks).

Free, stored data only. Each row has an id so the model can cite it. Rows are counts and quotes; the model never calculates.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.market_data.models import VenueReview
from apps.menu_analysis import api as menu_api
from apps.review_analysis import api as review_api

GENERIC_INGREDIENTS = {"salt", "pepper", "water", "oil", "sauce", "bread"}
MAX_DISH_ROWS, MAX_REQUEST_ROWS, MAX_COMPARISON_ROWS, MAX_INGREDIENT_ROWS = 80, 30, 15, 20


def _month_start(d, back):
    y, m = d.year, d.month - back
    while m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def _avg(values):
    return f"{sum(values) / len(values):.1f}" if len(values) >= 3 else "-"


def review_rows(venues, reviews_text_limit=None, review_days=None):
    """[(venue pk, review pk, stars float|None, date|None)] for the same reviews the pack lists (with text, unexpired)."""
    now = timezone.now()
    query = VenueReview.objects.filter(venue__in=venues).exclude(text="").filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=now))
    if review_days:
        query = query.filter(published_at__gte=now - timedelta(days=review_days))
    rows = query.values_list("venue_id", "pk", "rating", "published_at")
    return [(v, pk, float(r) if r is not None else None, p.date() if p else None) for v, pk, r, p in rows]


def timeline(venues, label, clean_numbers, review_days=None):
    """Review volume, rating and recency per venue over the same window (12 months to the newest stored review). Returns (text, ids)."""
    rows = review_rows(venues, review_days=review_days)
    dated = [r[3] for r in rows if r[3]]
    if not dated:
        return "Review timeline: no dated reviews stored.", {}
    end = max(dated)
    last_start, prev_start = _month_start(end, 11), _month_start(end, 23)
    months = [_month_start(end, b) for b in range(11, -1, -1)]
    lines = [f"Review timeline (code-calculated from stored reviews with text; the stored set may be a sample, so these are counts of what we hold, not each venue's true volume). "
             f"Window: last 12 months = {last_start.isoformat()} to {end.isoformat()}; previous 12 months = {prev_start.isoformat()} to before {last_start.isoformat()}. "
             "id | venue | reviews with text | first review | newest review | last 12 months | previous 12 months | avg stars last 12 | avg stars previous 12 | stars: 1-2 / 3 / 4 / 5 | by month (last 12)"]
    ids = {}
    n = 0
    market_months = Counter()
    for venue in venues:
        mine = [r for r in rows if r[0] == venue.pk]
        d = [r for r in mine if r[3]]
        last = [r for r in d if r[3] >= last_start]
        prev = [r for r in d if prev_start <= r[3] < last_start]
        stars = Counter((int(r[2]) if r[2] is not None else 0) for r in mine)
        by_month = Counter((r[3].year, r[3].month) for r in last)
        market_months.update((r[3].month) for r in d)
        n += 1
        line = (f"T{n} | {label(venue.pk)} | {len(mine)} | {min((r[3] for r in d), default=None) or '-'} | {max((r[3] for r in d), default=None) or '-'} | {len(last)} | {len(prev)} | "
                f"{_avg([r[2] for r in last if r[2] is not None])} | {_avg([r[2] for r in prev if r[2] is not None])} | {stars[1] + stars[2]} / {stars[3]} / {stars[4]} / {stars[5]} | "
                + " ".join(f"{m.strftime('%Y-%m')}:{by_month[(m.year, m.month)]}" for m in months))
        ids[f"T{n}"] = {"venue": venue.pk, "numbers": clean_numbers(line)}
        lines.append(line)
    n += 1
    line = f"T{n} | MARKET (all venues) | reviews by calendar month, all years held | " + " ".join(f"{date(2000, m, 1).strftime('%b')}:{market_months[m]}" for m in range(1, 13))
    ids[f"T{n}"] = {"venue": None, "numbers": clean_numbers(line)}
    lines.append(line)
    return "\n".join(lines), ids


def _pct(count, total):
    return f"{100 * count / total:.0f}%" if total else "-"


def read_reviews(subject, competitors, label, clean, clean_numbers, review_days=None):
    """What the stored review analysis found, aggregated in code. Returns (text, ids). A note when no analysis exists."""
    venues = [subject, *competitors]
    rows = review_rows(venues, review_days=review_days)
    owner = {pk: v for v, pk, _, _ in rows}
    signals = review_api.review_signals(owner)
    if not signals:
        return ("Review analysis tables: none. The review analysis has not been run on these venues' reviews, so there are no per-review topics, dish praise or requests to aggregate.", {})
    by_venue = defaultdict(lambda: defaultdict(list))  # venue -> review -> signals
    for rid, sigs in signals.items():
        by_venue[owner[rid]][rid] = sigs
    ids, lines, n = {}, [], 0

    def add(line, venue=None):
        nonlocal n
        n += 1
        row_id = f"A{n}"
        lines.append(f"{row_id} | {line}")
        ids[row_id] = {"venue": venue, "numbers": clean_numbers(lines[-1])}
        return row_id

    out = ["What the review analysis read (code-aggregated from per-review extraction by the review analysis; counts are distinct reviews; evidence ids are review ids).",
           "A-rows, topic mix: id | venue | reviews read | praise topics (reviews) | complaint topics (reviews)"]
    for venue in venues:
        reviews = by_venue.get(venue.pk, {})
        if not reviews:
            continue
        praise, complaint = defaultdict(set), defaultdict(set)
        for rid, sigs in reviews.items():
            for s in sigs:
                if s["topic"] in ("dish", "request", "occasion", "repeat_visit"):
                    continue
                if s["sentiment"] == "positive":
                    praise[s["topic"]].add(rid)
                elif s["sentiment"] == "negative":
                    complaint[s["topic"]].add(rid)
        top = lambda d: ", ".join(f"{t} {len(v)}" for t, v in sorted(d.items(), key=lambda kv: -len(kv[1]))[:6]) or "none"
        add(f"{label(venue.pk)} | {len(reviews)} | {top(praise)} | {top(complaint)}", venue.pk)
    out += lines
    lines.clear()

    out.append("A-rows, dishes guests name (praise = positive reviews, complaint = negative reviews; one row per venue and dish). id | venue | dish | praise | complaint | on this venue's menu | reviews")
    dish_rows = []
    for venue in venues:
        groups = defaultdict(lambda: {"pos": set(), "neg": set(), "all": set(), "menu": False})
        for rid, sigs in by_venue.get(venue.pk, {}).items():
            for s in sigs:
                if s["topic"] != "dish" and not s["normalized_target"]:
                    continue
                name = (s["normalized_target"] or s["target"]).strip().title()
                if not name:
                    continue
                g = groups[name]
                g["all"].add(rid)
                g["menu"] = g["menu"] or bool(s["normalized_target"])
                g["pos" if s["sentiment"] == "positive" else "neg" if s["sentiment"] == "negative" else "all"].add(rid)
        for name, g in groups.items():
            dish_rows.append((len(g["all"]), venue, name, g))
    for _, venue, name, g in sorted(dish_rows, key=lambda t: (-t[0], t[1].pk, t[2]))[:MAX_DISH_ROWS]:
        add(f"{label(venue.pk)} | {clean(name, 80)} | {len(g['pos'])} | {len(g['neg'])} | {'yes' if g['menu'] else 'no'} | " + ", ".join(f"R{r}" for r in sorted(g["all"])[:6]), venue.pk)
    out += lines
    lines.clear()

    requests = defaultdict(lambda: {"venues": set(), "reviews": set()})
    for venue in venues:
        for rid, sigs in by_venue.get(venue.pk, {}).items():
            for s in sigs:
                if s["stance"] == "request" or s["topic"] == "request":
                    key = (s["normalized_target"] or s["target"]).strip().lower()
                    if key:
                        requests[key]["venues"].add(venue.pk)
                        requests[key]["reviews"].add(rid)
    out.append("A-rows, things guests asked for or wished the venue had (grouped by what was requested; across venues). id | request | venues | reviews")
    for key, g in sorted(requests.items(), key=lambda kv: (-len(kv[1]["reviews"]), kv[0]))[:MAX_REQUEST_ROWS]:
        add(f"{clean(key, 80)} | {', '.join(label(v) for v in sorted(g['venues']))} | " + ", ".join(f"R{r}" for r in sorted(g["reviews"])[:6]))
    if not requests:
        lines.append("(no requests found)")
    out += lines
    lines.clear()

    out.append("A-rows, occasions guests mention (distinct reviews). id | venue | occasions")
    for venue in venues:
        occ = defaultdict(set)
        for rid, sigs in by_venue.get(venue.pk, {}).items():
            for s in sigs:
                if s["occasion"] not in ("", "not_stated"):
                    occ[s["occasion"]].add(rid)
        if occ:
            add(f"{label(venue.pk)} | " + ", ".join(f"{k} {len(v)}" for k, v in sorted(occ.items(), key=lambda kv: -len(kv[1]))), venue.pk)
    out += lines
    lines.clear()

    out.append("A-rows, guests comparing a venue with another place (the guest's own words). id | venue | review | quote")
    count = 0
    for venue in venues:
        for rid, sigs in by_venue.get(venue.pk, {}).items():
            for s in sigs:
                if s["stance"] == "comparison" and count < MAX_COMPARISON_ROWS:
                    count += 1
                    add(f"{label(venue.pk)} | R{rid} | {clean(s['evidence'], 200)}", venue.pk)
    out += lines
    lines.clear()

    out += _praised_ingredients(subject, competitors, by_venue, label, add, lines)
    return "\n".join(out), ids


def _praised_ingredients(subject, competitors, by_venue, label, add, lines):
    """Ingredients in dishes guests praise at competitors, and whether the subject's menu lists them. Rough: ingredient names are matched from the dish name."""
    subject_has = menu_api.menu_ingredient_names(subject)
    if subject_has is None:
        return ["A-rows, ingredients praised at rivals: the subject has no menu, so no comparison."]
    find = menu_api.ingredient_finder()
    per = defaultdict(lambda: {"venues": set(), "reviews": set()})
    for venue in competitors:
        known = menu_api.dish_ingredients(venue)
        for rid, sigs in by_venue.get(venue.pk, {}).items():
            for s in sigs:
                if s["sentiment"] != "positive" or (s["topic"] != "dish" and not s["normalized_target"]):
                    continue
                name = s["normalized_target"] or s["target"]
                for ingredient in known.get(menu_api.normalize_name(name)) or find(name):
                    if ingredient not in GENERIC_INGREDIENTS:
                        per[ingredient]["venues"].add(venue.pk)
                        per[ingredient]["reviews"].add(rid)
    ranked = sorted(per.items(), key=lambda kv: (-len(kv[1]["reviews"]), kv[0]))
    ranked = [kv for kv in ranked if len(kv[1]["reviews"]) >= 2][:MAX_INGREDIENT_ROWS]
    header = ["A-rows, ingredients in dishes guests praised at competitors (rough: matched from the dish name) and whether the subject's own menu lists the ingredient. id | ingredient | praised-dish reviews | competitor venues | subject menu lists it | reviews"]
    if not ranked:
        return header + ["(no ingredient was praised in at least two reviews)"]
    for ingredient, g in ranked:
        add(f"{ingredient} | {len(g['reviews'])} | {len(g['venues'])} | {'yes' if ingredient in subject_has else 'NO'} | " + ", ".join(f"R{r}" for r in sorted(g["reviews"])[:6]))
    out = header + lines[:]
    lines.clear()
    return out
