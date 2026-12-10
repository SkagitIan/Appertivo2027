"""Code-only counts over the stored reviews that go into the pack: keyword aspect counts, guest origin cues, owner replies and venues named by guests.

These are rough keyword counts, labeled as such in the pack; the model interprets them but never recounts.
"""
import re

ASPECTS = {
    "waits or slow service": r"\b(wait(ed|ing)? (for )?(an? )?(hour|\d+ min|long|forever|ages)|long wait|slow|forgot(ten)?|took (forever|too long)|over an hour)\b",
    "rude or inattentive service": r"\b(rude|ignored|inattentive|unfriendly|attitude|never came back|dismissive)\b",
    "attentive or friendly service": r"\b(attentive|friendly|welcoming|great service|excellent service|wonderful (server|waitress|waiter)|fantastic (server|waitress|waiter))\b",
    "price or value complaints": r"\b(overpriced|expensive|pricey|not worth|rip[- ]?off|too much for)\b",
    "good value praise": r"\b(great value|good value|worth (it|every)|reasonabl[ey]|fair price|affordable)\b",
    "food cold, dry or overcooked": r"\b(cold|dry|overcooked|tough|bland|flavorless|undercooked|soggy|greasy)\b",
    "noise or crowding": r"\b(loud|noisy|crowded|cramped|too busy)\b",
    "reservations": r"\b(reservation|reserved|booked)\b",
    "dietary needs (gluten, vegan, allergy)": r"\b(gluten|vegan|vegetarian|allerg\w*|dairy[- ]free)\b",
    "events, trivia, live music, happy hour": r"\b(trivia|live music|happy hour|karaoke|band|special event)\b",
}
ORIGIN = {
    "visitor cues": r"\b(visiting|vacation|tourist|passing through|in town for|out of town|road trip|from (seattle|portland|vancouver|canada)|first time (here|in))\b",
    "local or regular cues": r"\b(local|locals|regular|regulars|always come|come here often|our go-to|go-to|every (week|month)|been coming)\b",
}
_COMPILED = {k: re.compile(v, re.I) for k, v in {**ASPECTS, **ORIGIN}.items()}
GENERIC_NAME_WORDS = {"the", "and", "restaurant", "bar", "grill", "cafe", "house", "kitchen", "eatery", "pub", "at", "of", "co", "company", "steakhouse", "steak", "chop", "bistro", "diner"}


def keyword_counts(reviews_by_venue):
    """{label: {venue pk: (reviews matching, reviews with text)}} for every aspect and origin cue."""
    out = {}
    for label, pattern in _COMPILED.items():
        out[label] = {pk: (sum(1 for r in reviews if pattern.search(r["text"])), len(reviews)) for pk, reviews in reviews_by_venue.items()}
    return out


def owner_reply_counts(reviews_by_venue):
    return {pk: (sum(1 for r in reviews if r["reply"]), len(reviews)) for pk, reviews in reviews_by_venue.items()}


def _name_phrase(name):
    words = [w for w in re.findall(r"[a-z0-9']+", name.lower().replace("’", "'")) if w not in GENERIC_NAME_WORDS]
    return words


def venue_mentions(venues, reviews_by_venue):
    """[(review id, from venue pk, named venue pk, matched phrase)]: reviews at one venue that name another venue in the set.

    A venue is matched by its distinctive words as a phrase (2+ words), or by one distinctive word of 6+ letters that no other venue shares.
    """
    phrases = {v.pk: _name_phrase(v.name) for v in venues}
    word_counts = {}
    for words in phrases.values():
        for w in set(words):
            word_counts[w] = word_counts.get(w, 0) + 1
    found = []
    for venue_pk, reviews in reviews_by_venue.items():
        for r in reviews:
            tokens = re.findall(r"[a-z0-9']+", r["text"].lower().replace("’", "'"))
            for other, words in phrases.items():
                if other == venue_pk or not words:
                    continue
                if len(words) >= 2:
                    hit = any(tokens[i:i + len(words)] == words for i in range(len(tokens) - len(words) + 1))
                else:
                    hit = len(words[0]) >= 6 and word_counts[words[0]] == 1 and words[0] in tokens
                if hit:
                    found.append((r["id"], venue_pk, other, " ".join(words)))
    return found
