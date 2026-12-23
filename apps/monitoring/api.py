"""What other apps (the Appertivo page) read from monitoring. Database reads only."""
from . import checks
from .delta import _key
from .models import MonitorCheck


def latest_change_check(restaurant):
    """The newest finished check that compared two lists (weekly or owner-asked)."""
    return MonitorCheck.objects.filter(restaurant=restaurant, status=MonitorCheck.Status.COMPLETE).exclude(delta={}).first()


def trend_for(trends, dish_name):
    """The up/down trend for one dish name from `page_state()['trends']`, or None."""
    return trends.get(_key(dish_name))


def page_state(restaurant):
    """{active, working, trends, moves, when, on_demand_left} for the Appertivo page. `active` = the owner may use monitoring."""
    from apps.billing import access

    check = latest_change_check(restaurant)
    running = checks.running_check(restaurant)
    return {
        "active": access.monitoring_active(restaurant.organization),
        "working": running is not None,
        "trends": (check.delta.get("dishes") if check else None) or {},
        "moves": (check.delta.get("moves") if check else None) or [],
        "when": check.finished_at if check else None,
        "on_demand_left": checks.on_demand_left(restaurant),
    }
