from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="delivery_builder.run", queue="openai")
def run_build_job(build_id):
    from apps.delivery_builder.services.build import execute

    close_old_connections()
    try:
        execute(build_id)
    finally:
        close_old_connections()
