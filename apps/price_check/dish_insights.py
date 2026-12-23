"""The "Price a new dish" list: the owner's searches, newest first, each priced again from the menus as they are now. Stored data only."""
from apps.price_check import dish_find, services
from apps.price_check.models import DishQuery

HISTORY_LIMIT = 12


def searches(restaurant, shown=None):
    """One entry per dish name. `shown` (a finished search) is the one opened; it is listed even when older than the rest."""
    latest, seen = [], set()
    for past in DishQuery.objects.filter(restaurant=restaurant, status=DishQuery.Status.COMPLETE).order_by("-created_at", "-pk")[:60]:
        if past.text.lower() not in seen:
            seen.add(past.text.lower())
            latest.append(past)
    latest = latest[:HISTORY_LIMIT]
    if shown is not None and shown.pk not in {p.pk for p in latest}:
        latest = [shown, *[p for p in latest if p.text.lower() != shown.text.lower()]][:HISTORY_LIMIT]
    if not latest:
        return []
    rows = services.menu_rows(restaurant)
    return [{"record": past, "data": dish_find.result(restaurant, past.answer, exclude=past.removed, rows=rows)} for past in latest]
