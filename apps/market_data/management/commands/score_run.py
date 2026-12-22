import json

from django.core.management.base import BaseCommand, CommandError

from apps.market_data.models import AcquisitionRun
from apps.market_data.services.quality import score_run


class Command(BaseCommand):
    help = "Score the stored data quality of an acquisition run without making provider calls."

    def add_arguments(self, parser):
        parser.add_argument("--run", type=int, help="AcquisitionRun primary key.")
        parser.add_argument("--venue", help="Google Place ID; scores the newest acquisition run for that venue.")
        parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON instead of the human-readable checklist.")

    def handle(self, *args, run, venue, as_json, **options):
        if not run and not venue:
            raise CommandError("Pass --run <id> or --venue <Google Place ID>.")
        if run:
            record = AcquisitionRun.objects.select_related("subject").filter(pk=run).first()
        else:
            record = AcquisitionRun.objects.select_related("subject").filter(subject__google_place_id=venue).order_by("-started_at").first()
        if record is None:
            raise CommandError("Acquisition run not found.")

        result = score_run(record)
        if as_json:
            self.stdout.write(json.dumps(result, indent=2))
            return

        overall = result["overall"]
        self.stdout.write(f"{result['run']['subject']} — run {result['run']['id']} — {overall['grade'].upper()} ({overall['score']}/100)")
        self.stdout.write(overall["recommendation"])
        for check in result["checks"]:
            self.stdout.write(f"[{check['grade'].upper():4}] {check['label']}: {check['detail']}")
