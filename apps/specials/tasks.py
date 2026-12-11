from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="specials.run", queue="openai")
def run_special_job(request_id):
    from apps.specials.services import execute

    close_old_connections()
    try:
        execute(request_id)
    finally:
        close_old_connections()
