from django.conf import settings
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="monitoring.finish_check", queue="default")
def finish_check(check_id):
    from . import checks

    close_old_connections()
    try:
        checks.finish(check_id)
    finally:
        close_old_connections()


@app.periodic(cron=settings.MONITORING["WEEKLY_CRON"])
@app.task(name="monitoring.weekly", queue="default")
def weekly(timestamp=None):
    from . import checks

    if not settings.MONITORING["ENABLED"]:
        return
    close_old_connections()
    try:
        checks.weekly()
    finally:
        close_old_connections()
