from django.conf import settings
from procrastinate.contrib.django import app


@app.periodic(cron="* * * * *")
@app.task(name="ops.publish_repair", queue="default")
def publish_repair(timestamp=None):
    if settings.REPAIR_TOKEN and settings.REPAIR_QUEUE:
        from .services.repairs import publish

        publish()
