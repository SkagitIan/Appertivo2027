from django.conf import settings
from django.db import close_old_connections
from procrastinate.contrib.django import app


@app.periodic(cron=settings.WATCH_CRON)
@app.task(name="price_check.watch_checks", queue="default")
def run_watch_checks(timestamp=None):
    from apps.price_check.watch import run_due

    close_old_connections()
    try:
        run_due()
    finally:
        close_old_connections()


@app.task(name="price_check.match", queue="openai")
def run_match_job(match_id):
    from apps.price_check.llm_match import execute

    close_old_connections()
    try:
        execute(match_id)
    finally:
        close_old_connections()


@app.task(name="price_check.dish_query", queue="openai")
def run_dish_query_job(query_id):
    from apps.price_check.dish_find import execute

    close_old_connections()
    try:
        execute(query_id)
    finally:
        close_old_connections()


@app.task(name="price_check.menu_opportunities", queue="openai")
def run_opportunity_job(run_id):
    from apps.price_check.opportunity_analysis import execute

    close_old_connections()
    try:
        execute(run_id)
    finally:
        close_old_connections()
