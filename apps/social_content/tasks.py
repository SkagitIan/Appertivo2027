from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.task(name="social_content.generate", queue="openai")
def generate_social_content(content_id):
    from .services import execute

    close_old_connections()
    try:
        execute(content_id)
    finally:
        close_old_connections()


@app.task(name="social_content.image", queue="openai")
def generate_social_image(content_id):
    from .services import make_image

    close_old_connections()
    try:
        make_image(content_id)
    finally:
        close_old_connections()
