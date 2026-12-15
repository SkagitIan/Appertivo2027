from django.conf import settings
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.periodic(cron=settings.PROSPECTS["SWEEP_CRON"])
@app.task(name="prospects.sweep", queue="default")
def sweep(timestamp=None):
    """Draft a prospect for every new restaurant that has a website and a stored menu. Free (stored data only), a few per run."""
    from .sweep import run

    close_old_connections()
    try:
        run(limit=settings.PROSPECTS["SWEEP_BATCH"])
    finally:
        close_old_connections()


@app.periodic(cron=settings.PROSPECTS["SEND_CRON"])
@app.task(name="prospects.send_due", queue="default")
def send_due(timestamp=None):
    from .send import send_due as run

    close_old_connections()
    try:
        run()
    finally:
        close_old_connections()


@app.task(name="prospects.backfill", queue="default")
def backfill(limit=200):
    """The staff "Draft more" button: the same sweep with a bigger batch."""
    from .sweep import run

    close_old_connections()
    try:
        run(limit=limit)
    finally:
        close_old_connections()
