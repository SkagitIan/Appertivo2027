"""Full-context market synthesis for a venue. --dry-run (or no --run) builds the pack and prints sizes only: no AI call."""
from django.core.management.base import BaseCommand, CommandError

from apps.market_data.models import Venue
from apps.market_synthesis.services import runner
from apps.market_synthesis.services.pack import build_pack


class Command(BaseCommand):
    help = "Preview (default) or run (--run, one paid AI call) a full-context synthesis for a venue."

    def add_arguments(self, parser):
        parser.add_argument("--venue", required=True, help="Google place id of the subject")
        parser.add_argument("--competitor", action="append", default=[], help="Google place id of a competitor (repeat); default: all other venues in its latest competitor set")
        parser.add_argument("--run", action="store_true", help="Make the paid call (inline, here)")
        parser.add_argument("--save-pack", help="Write the pack text to this file")

    def handle(self, *args, venue, competitor, run, save_pack, **options):
        subject = Venue.objects.filter(google_place_id=venue).first()
        if subject is None:
            raise CommandError(f"No venue with place id {venue}")
        if competitor:
            rivals = list(Venue.objects.filter(google_place_id__in=competitor))
        else:
            from apps.review_analysis.services.runner import competitors_from_latest_set
            rivals = list(competitors_from_latest_set(subject))
        info = runner.plan(subject, rivals)
        for name, s in info["sections"].items():
            self.stdout.write(f"  {name}: {s['rows']} rows, {s['chars']} chars, about {s['approx_tokens']} tokens")
        self.stdout.write(f"Total about {info['approx_input_tokens']} tokens (limit {info['token_cap']}); model {info['provider']}/{info['model']}; planned AI calls: {info['planned_ai_calls']}"
                          + (" (identical pack already analyzed)" if info["already_analyzed"] else ""))
        if save_pack:
            with open(save_pack, "w", encoding="utf-8") as fh:
                fh.write(build_pack(subject, rivals)["text"])
            self.stdout.write(f"Pack written to {save_pack}")
        if not info["within_cap"]:
            raise CommandError("The pack is over the token limit; nothing was sent.")
        if run:
            result = runner.run_synthesis(runner.create_run(subject, rivals))
            self.stdout.write(f"Done: {len(result.findings)} findings kept, {len(result.dropped)} dropped. Open the run in Django admin.")
