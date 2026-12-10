from django.core.management.base import BaseCommand, CommandError

from apps.restaurants.models import Restaurant
from apps.workspace import report_chain


class Command(BaseCommand):
    help = "Show what the automatic report chain would do and spend for a restaurant (default), or run it with --run (paid AI calls, capped)."

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True)
        parser.add_argument("--run", action="store_true", help="Make the paid calls now, in this process.")

    def handle(self, *args, **options):
        restaurant = Restaurant.objects.filter(pk=options["restaurant"]).first()
        if restaurant is None:
            raise CommandError("No such restaurant.")
        info = report_chain.plan(restaurant)
        if not info["ready"]:
            raise CommandError(info["reason"])
        for step in info["steps"]:
            self.stdout.write(f"{step['step']}: {step['ai_calls']} AI call(s) ({step['note']})")
        self.stdout.write(f"Total {info['total_ai_calls']} AI call(s); chain ceiling {info['ceiling']}; {'within' if info['within_ceiling'] else 'OVER'} the ceiling.")
        if not options["run"]:
            self.stdout.write("Dry run: nothing was spent. Add --run to make the calls.")
            return
        from apps.market_data.models import AcquisitionRun

        run = AcquisitionRun.objects.filter(restaurant=restaurant, kind=AcquisitionRun.Kind.FULL).order_by("-started_at").first()
        if run is None:
            raise CommandError("This restaurant has no collection run to build on.")
        run.report_stage = "queued"
        run.save(update_fields=["report_stage"])
        report_chain.build(run.pk)
        self.stdout.write("Chain finished.")
