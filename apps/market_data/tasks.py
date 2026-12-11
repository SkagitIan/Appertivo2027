"""Procrastinate entry point. One job type runs one AcquisitionTask by id; all logic lives in services."""
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="market_data.execute_acquisition_task")
def execute_acquisition_task(task_id):
    from apps.market_data.services.runner import execute_task

    close_old_connections()
    try:
        execute_task(task_id)
    finally:
        close_old_connections()


@app.task(name="market_data.backfill_reviews")
def backfill_reviews(venue_id, days=None, limit=None):
    from apps.market_data.models import Venue
    from apps.market_data.services.backfill import run_backfill

    close_old_connections()
    try:
        run_backfill(Venue.objects.get(pk=venue_id), days, limit)
    finally:
        close_old_connections()


@app.task(name="market_data.remind_competitor_list", queue="default")
def remind_competitor_list(run_id):
    from apps.market_data.services.runner import remind_competitor_list as remind

    remind(run_id)


@app.task(name="market_data.process_menu_upload", queue="openai")
def process_menu_upload(run_id):
    from apps.market_data.services.runner import finish_menu_upload

    close_old_connections()
    try:
        finish_menu_upload(run_id)
    finally:
        close_old_connections()


@app.periodic(cron="17 4 * * *")
@app.task(name="market_data.nightly_housekeeping", queue="default")
def nightly_housekeeping(timestamp=None):
    from apps.market_data.maintenance import purge_expired

    close_old_connections()
    try:
        purge_expired()
    finally:
        close_old_connections()
