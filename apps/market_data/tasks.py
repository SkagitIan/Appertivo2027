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
