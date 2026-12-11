from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="prompt_lab.run", queue="openai")
def run_lab_job(run_id):
    from apps.prompt_lab.services.lab import execute

    close_old_connections()
    try:
        execute(run_id)
    finally:
        close_old_connections()
