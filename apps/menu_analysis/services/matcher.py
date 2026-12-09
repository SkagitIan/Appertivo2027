"""Alias matching: find vocabulary ingredients in menu text. Pure code, no AI.

Matches the longest vocabulary phrase at each position, folds simple plurals, and skips
negated mentions ("no onions", "without cheese", "gluten free" style phrases).
"""
import re
import unicodedata

MAX_PHRASE_WORDS = 5
NEGATORS = {"no", "without", "hold", "omit", "free", "minus"}
SKIP_SINGULAR_ENDINGS = ("ss", "us", "is")


def normalize(text):
    folded = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def singular(word):
    if len(word) <= 3 or word.endswith(SKIP_SINGULAR_ENDINGS):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses", "oes")):
        return word[:-2]
    return word[:-1] if word.endswith("s") else word


def tokens(text):
    return tuple(singular(word) for word in normalize(text).split())


def build_lookup(ingredients):
    """Map a phrase (tuple of folded words) to an ingredient. `ingredients` yields (ingredient, [aliases])."""
    lookup = {}
    for ingredient, aliases in ingredients:
        for phrase in [ingredient.name, *aliases]:
            key = tokens(phrase)
            if key and len(key) <= MAX_PHRASE_WORDS:
                lookup.setdefault(key, ingredient)
    return lookup


def find_matches(text, lookup):
    """Return the ingredients named in `text`, in order of first mention, without duplicates.

    Commas, semicolons, periods, colons, slashes and parentheses end a negation ("no onions, tomato" keeps the tomato).
    """
    found, seen = [], set()
    for segment in re.split(r"[,;.:/()]", str(text or "")):
        _match_segment(segment, lookup, found, seen)
    return found


def _match_segment(segment, lookup, found, seen):
    words = tokens(segment)
    i = 0
    while i < len(words):
        for size in range(min(MAX_PHRASE_WORDS, len(words) - i), 0, -1):
            ingredient = lookup.get(words[i:i + size])
            if ingredient is None:
                continue
            negated = any(word in NEGATORS for word in words[max(0, i - 2):i]) or (i + size < len(words) and words[i + size] == "free")
            if not negated and ingredient.pk not in seen:
                seen.add(ingredient.pk)
                found.append(ingredient)
            i += size - 1
            break
        i += 1
    return found
