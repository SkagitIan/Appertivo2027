"""Procrastinate entry point for the automatic report chain. Logic lives in report_chain.py."""
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="workspace.build_report", queue="openai")
def build_report_job(run_id):
    from apps.workspace.report_chain import build

    close_old_connections()
    try:
        build(run_id)
    finally:
        close_old_connections()


@app.periodic(cron="23 * * * *")
@app.task(name="workspace.lifecycle_emails", queue="default")
def lifecycle_emails(timestamp=None):
    from django.conf import settings

    from apps.workspace.lifecycle import send_due

    if not settings.LIFECYCLE_EMAILS_ENABLED:
        return
    close_old_connections()
    try:
        send_due()
    finally:
        close_old_connections()
