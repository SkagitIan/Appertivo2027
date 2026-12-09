"""Start a market data acquisition run for an owner's restaurant.

    python manage.py acquire_market_data --restaurant 12            # queue it for the worker
    python manage.py acquire_market_data --restaurant 12 --inline   # run it here, no worker needed

Makes paid provider requests. Staff tool only.
"""
import json

from django.core.management.base import BaseCommand, CommandError
from django.test.utils import override_settings

from apps.market_data.services import dispatch
from apps.market_data.services.runner import run_summary, start_run
from apps.restaurants.models import Restaurant


class Command(BaseCommand):
    help = "Start (or resume) market data acquisition for a restaurant. Makes paid provider requests."

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True, help="Restaurant primary key.")
        parser.add_argument("--force", action="store_true", help="Ignore cached data and fetch everything again.")
        parser.add_argument("--budget", type=str, default=None, help="Run budget in USD (overrides MARKET_DATA_RUN_BUDGET_USD).")
        parser.add_argument("--inline", action="store_true", help="Run every task in this process, waiting out provider delays.")

    def handle(self, *args, restaurant, force, budget, inline, **options):
        target = Restaurant.objects.filter(pk=restaurant).first()
        if target is None:
            raise CommandError(f"Restaurant {restaurant} not found.")
        if inline:
            from django.conf import settings

            market = {**settings.MARKET_DATA, "DISPATCH": "inline"}
            with override_settings(MARKET_DATA=market):
                dispatch.clear_inline()
                run = start_run(target, force_refresh=force, budget_usd=budget)
                dispatch.drain_inline(honor_delays=True, max_steps=5000)
        else:
            run = start_run(target, force_refresh=force, budget_usd=budget)
            self.stdout.write("Queued. Run the worker with: python manage.py procrastinate worker")
        run.refresh_from_db()
        self.stdout.write(json.dumps(run_summary(run), indent=2))
