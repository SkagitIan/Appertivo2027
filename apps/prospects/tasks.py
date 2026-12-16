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


@app.task(name="prospects.generate_copy", queue="openai")
def generate_copy(prospect_id, user_id=None):
    """Generate one grounded, review-only AI copy suggestion for staff."""
    from apps.accounts.models import User
    from . import build
    from .models import Prospect

    close_old_connections()
    try:
        prospect = Prospect.objects.get(pk=prospect_id)
        user = User.objects.filter(pk=user_id).first() if user_id else None
        prospect.ai_copy_status, prospect.ai_copy_error = "pending", ""
        prospect.save(update_fields=["ai_copy_status", "ai_copy_error", "updated_at"])
        try:
            build.ai_copy(prospect, user=user)
        except Exception as error:
            prospect.ai_copy_status = "failed"
            prospect.ai_copy_error = f"{type(error).__name__}: {str(error)[:260]}"
            prospect.save(update_fields=["ai_copy_status", "ai_copy_error", "updated_at"])
            raise
    finally:
        close_old_connections()
