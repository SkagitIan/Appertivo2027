"""Which reviews name which dish (whole-word phrase match on the dish name). Rough by design: only distinctive names are matched."""
from apps.menu_analysis.services.matcher import tokens

GENERIC_SINGLE = {"chicken", "burger", "sandwich", "special", "seafood", "dessert", "platter", "entree", "dinner", "lunch", "brunch", "sample"}


def _usable(name_tokens):
    return len(name_tokens) >= 2 or (len(name_tokens) == 1 and len(name_tokens[0]) >= 7 and name_tokens[0] not in GENERIC_SINGLE)


def _has_phrase(words, phrase):
    n = len(phrase)
    return n > 0 and any(words[i:i + n] == phrase for i in range(len(words) - n + 1))


def dish_mentions(dishes, reviews):
    prepared = [(rid, tokens(text)) for rid, text in reviews]
    out = {}
    for dish_id, name in dishes:
        name_tokens = tokens(name)
        if not _usable(name_tokens):
            continue
        found = [rid for rid, words in prepared if _has_phrase(words, name_tokens)]
        if found:
            out[dish_id] = found
    return out
