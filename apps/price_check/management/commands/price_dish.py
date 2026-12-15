from django.core.management.base import BaseCommand, CommandError

from apps.price_check import dish_find
from apps.price_check.models import DishQuery
from apps.restaurants.models import Restaurant


class Command(BaseCommand):
    help = ("What do nearby rivals charge for a new dish? Without --run it only prints the plan (no calls). --run queues one capped model call "
            "for the worker (or reuses an identical saved answer and prints it). --show <query id> prints a saved answer.")

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True)
        parser.add_argument("--query", help='The dish, e.g. "fish sandwich".')
        parser.add_argument("--notes", default="", help="Optional: what you mean by it.")
        parser.add_argument("--price", help="Optional price you are considering; only placed against the rivals.")
        parser.add_argument("--run", action="store_true")
        parser.add_argument("--show", type=int, help="Print a saved search by id.")

    def handle(self, *args, restaurant, query, notes, price, run, show, **options):
        try:
            record_for = Restaurant.objects.get(pk=restaurant)
        except Restaurant.DoesNotExist:
            raise CommandError("No such restaurant.")
        if show:
            try:
                record = DishQuery.objects.get(pk=show, restaurant=record_for)
            except DishQuery.DoesNotExist:
                raise CommandError("No such search for that restaurant.")
            self.stdout.write(f"status: {record.status}  cost: {record.estimated_cost_usd}  {record.error}")
            for line in dish_find.summary(record, price):
                self.stdout.write(line)
            return
        if not query:
            raise CommandError("Pass --query.")
        for key, value in dish_find.plan(record_for, query, notes).items():
            self.stdout.write(f"{key}: {value}")
        if not run:
            self.stdout.write("Dry run only. Add --run to make the call.")
            return
        record, reason = dish_find.start(record_for, query, notes)
        self.stdout.write(reason)
        if record and record.status in ("complete", "failed"):
            for line in dish_find.summary(record, price):
                self.stdout.write(line)
        elif record:
            self.stdout.write(f"Search {record.pk} queued; read it with --show {record.pk}.")
