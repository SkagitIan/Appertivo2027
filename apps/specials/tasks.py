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


@app.task(name="specials.image", queue="openai")
def run_image_job(request_id, model=None):
    from apps.specials.services import make_image

    close_old_connections()
    try:
        make_image(request_id, model=model)
    finally:
        close_old_connections()
