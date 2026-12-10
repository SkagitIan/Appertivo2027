"""Procrastinate entry point: the paid AI ingredient pass for one venue runs here, never in a web request."""
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="menu_analysis.resolve_ai", queue="openai")
def resolve_ai_job(venue_id):
    from apps.menu_analysis.services.dispatch import execute_ai

    close_old_connections()
    try:
        execute_ai(venue_id)
    finally:
        close_old_connections()
