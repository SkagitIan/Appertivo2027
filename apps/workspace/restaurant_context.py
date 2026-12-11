"""What kind of restaurant this is, as text for AI contexts. Shared by every tool that sends a restaurant profile to the model (stored data only)."""


GENERIC_TYPES = {"point_of_interest", "establishment", "food", "service", "restaurant", "store"}
SERVICE_LABELS = {"dineIn": "dine-in", "takeout": "takeout", "delivery": "delivery", "reservable": "takes reservations", "servesBreakfast": "serves breakfast",
                  "servesBrunch": "serves brunch", "servesLunch": "serves lunch", "servesDinner": "serves dinner", "servesBeer": "beer", "servesWine": "wine",
                  "servesCocktails": "cocktails", "servesVegetarianFood": "vegetarian options", "goodForGroups": "good for groups", "goodForChildren": "good for children",
                  "outdoorSeating": "outdoor seating", "goodForWatchingSports": "good for watching sports", "liveMusic": "live music"}


def _text(value):
    return value.get("text", "") if isinstance(value, dict) else (value or "")


def profile_text(restaurant):
    """What kind of restaurant this is, from the saved Google Places details (stored data only), so the model judges and invents for the right kind of place."""
    venue = restaurant.venue
    p = (venue.places_normalized if venue else None) or {}
    lines = [f"Name: {restaurant.name}"]
    place = ", ".join(x for x in (restaurant.city, restaurant.region) if x) or (venue.city if venue else "")
    if place:
        lines.append(f"Location: {place}")
    if restaurant.cuisine:
        lines.append(f"Cuisine (owner-entered): {restaurant.cuisine}")
    kind = _text(p.get("primary_type_display_name")) or (venue.primary_type if venue else "")
    if kind:
        lines.append(f"Google lists it as: {kind}")
    types = [t.replace("_", " ") for t in (p.get("types") or []) if t not in GENERIC_TYPES][:6]
    if types:
        lines.append("Google place types: " + ", ".join(types))
    level = str(p.get("price_level") or "").replace("PRICE_LEVEL_", "").replace("_", " ").lower()
    rng = p.get("price_range") or {}
    low, high = (rng.get("startPrice") or {}).get("units"), (rng.get("endPrice") or {}).get("units")
    if level or low:
        lines.append("Price level: " + (level or "unknown") + (f"; guests typically spend about ${low} to ${high} per person (Google's range)" if low and high else ""))
    if p.get("rating"):
        lines.append(f"Google rating: {p['rating']} from {p.get('user_rating_count')} reviews")
    summary = _text(p.get("editorial_summary"))
    if summary:
        lines.append(f"Google's description: {summary}")
    flags = p.get("service_attributes") or {}
    on = [SERVICE_LABELS[k] for k, v in flags.items() if v is True and k in SERVICE_LABELS]
    off = [SERVICE_LABELS[k] for k in ("dineIn", "takeout", "delivery") if flags.get(k) is False]
    if on:
        lines.append("Offers: " + ", ".join(on))
    if off:
        lines.append("Does not offer: " + ", ".join(off))
    return "\n".join(lines)
