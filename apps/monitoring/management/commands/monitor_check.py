import json

from django.core.management.base import BaseCommand, CommandError

from apps.monitoring import checks
from apps.monitoring.models import MonitorCheck
from apps.restaurants.models import Restaurant


class Command(BaseCommand):
    help = "Weekly monitoring check for one restaurant. Dry run by default: shows what a check would do and spend at most. --run starts it (paid, capped)."

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True)
        parser.add_argument("--run", action="store_true")

    def handle(self, *args, restaurant, run, **options):
        try:
            target = Restaurant.objects.select_related("organization").get(pk=restaurant)
        except Restaurant.DoesNotExist as error:
            raise CommandError("No such restaurant.") from error
        self.stdout.write(json.dumps(checks.plan(target), indent=2, default=str))
        if not run:
            self.stdout.write("Dry run: nothing started. Add --run to start the check.")
            return
        try:
            check = checks.start_check(target, MonitorCheck.Kind.ON_DEMAND, enforce_plan=False)
        except checks.Refused as refusal:
            raise CommandError(str(refusal)) from refusal
        self.stdout.write(f"Started check {check.pk} (price run {check.run_id}).")
