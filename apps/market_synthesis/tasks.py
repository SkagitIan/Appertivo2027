from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="market_synthesis.run", queue="openai")
def run_synthesis_job(run_id):
    from apps.market_synthesis.services.dispatch import execute

    close_old_connections()
    try:
        execute(run_id)
    finally:
        close_old_connections()
