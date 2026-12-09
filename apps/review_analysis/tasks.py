"""Procrastinate entry point: one job runs one review analysis by id. All logic lives in services."""
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="review_analysis.run", queue="openai")
def run_analysis_job(run_id):
    from apps.review_analysis.services.dispatch import execute

    close_old_connections()
    try:
        execute(run_id)
    finally:
        close_old_connections()
