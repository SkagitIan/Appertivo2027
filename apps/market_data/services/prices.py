"""Deterministic price selection for menu items.

Menu extraction keeps the exact displayed text and may also keep explicitly
labelled options.  Comparisons need one representative base price, but must
not silently choose a half portion, kids' portion, side or add-on.
"""
import re
from decimal import Decimal, InvalidOperation


SKIP_LABELS = re.compile(r"\b(?:half|half-size|small|side|kids?|children|add(?:-on)?|extra|option|upcharge|supplement)\b", re.I)
BASE_LABELS = re.compile(r"\b(?:full|regular|standard|main|entree|entrée|large|whole|base)\b", re.I)
AMOUNTS = re.compile(r"\$?\s*(\d{1,4}(?:\.\d{1,2})?)")


def _amount(value):
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result > 0 else None


def _option_values(item):
    values = []
    for option in getattr(item, "price_options", None) or []:
        if not isinstance(option, dict):
            continue
        amount = _amount(option.get("price"))
        if amount is None:
            continue
        label = str(option.get("label") or option.get("size") or option.get("portion") or "").strip()
        values.append((label, amount))
    return values


def _text_values(text):
    """Return labelled amount segments from a displayed price string."""
    text = str(text or "").strip()
    if not text:
        return []
    # A semicolon introduces an add-on in the site's observed format.  The
    # first amount is the base price even when the add-on is cheaper.
    if re.search(r";\s*(?:add|extra|upgrade|supplement)\b", text, re.I):
        match = AMOUNTS.search(text)
        return [("base", _amount(match.group(1)))] if match else []
    segments = re.split(r"\s*(?:/|\||,|\bor\b)\s*", text, flags=re.I)
    values = []
    for segment in segments:
        match = AMOUNTS.search(segment)
        amount = _amount(match.group(1)) if match else None
        if amount is not None:
            values.append((segment, amount))
    return values


def comparison_price(item):
    """Return the observed price used for comparisons, or ``None``.

    Explicitly labelled structured options win.  Otherwise a displayed
    multi-price string is interpreted conservatively: a segment marked half,
    small, kids or add-on is excluded and a full/regular segment is preferred.
    A single stored numeric price remains the fallback for legacy rows.
    """
    options = _option_values(item)
    text_values = options or _text_values(getattr(item, "price_text", ""))
    if text_values:
        labelled = [(label, amount) for label, amount in text_values if not SKIP_LABELS.search(label)]
        if labelled:
            explicit = [(label, amount) for label, amount in labelled if BASE_LABELS.search(label)]
            return (explicit or labelled)[0][1]
    return _amount(getattr(item, "price_min", None)) or _amount(getattr(item, "price_max", None))


def normalized_price_options(values, *, limit=20):
    """Sanitize structured extraction output before storing it in JSON."""
    out = []
    for option in values or []:
        if not isinstance(option, dict):
            continue
        amount = _amount(option.get("price"))
        if amount is None:
            continue
        label = str(option.get("label") or option.get("size") or option.get("portion") or "").strip()
        if not label:
            label = "base"
        out.append({"label": label[:80], "price": float(amount)})
        if len(out) >= limit:
            break
    return out
