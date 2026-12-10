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
