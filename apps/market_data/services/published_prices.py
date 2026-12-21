"""Recover missing numeric prices from exact, single-price menu lines."""
import re
from collections import defaultdict
from decimal import Decimal

from apps.market_data.models import MenuItem


def key(name):
    return " ".join(name.strip(" -*#_•").casefold().split())


def index_pages(pages):
    evidence = defaultdict(list)
    for page in pages:
        lines = [line.strip() for line in page["markdown"].splitlines() if line.strip()]
        for i, line in enumerate(lines):
            name = key(line)
            if not name or not any(c.isalpha() for c in name):
                continue
            following = lines[i + 1:i + 3]
            price = following[0].strip("* ") if following else ""
            if not re.fullmatch(r"(?:\$\s*\d{1,4}(?:\.\d\d)?|\d{1,4}\.\d\d)", price):
                price = ""
            if len(following) > 1 and re.fullmatch(r"[*$\d. ]+", following[1]):
                price = ""
            evidence[(page["url"], name)].append(price)
    return evidence


def recover(menu, pages):
    """Preserve the model response and keep the observed source beside each correction."""
    missing = list(menu.items.filter(source_kind="text", price_min=None, price_max=None, price_text=""))
    if not missing:
        return
    index = index_pages(pages)
    corrections = []
    for item in missing:
        prices = index.get((item.source_url, key(item.name)), [])
        if len(prices) != 1 or not prices[0]:
            continue
        amount = Decimal(prices[0].lstrip("$ "))
        if amount <= 0:
            continue
        item.price_text = prices[0]
        item.price_min = amount
        item.evidence_excerpt = f"{item.name}\n{item.price_text}"
        corrections.append(item)
    if corrections:
        MenuItem.objects.bulk_update(corrections, ["price_min", "price_text", "evidence_excerpt"])
