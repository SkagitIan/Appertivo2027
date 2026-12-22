"""Machine-readable entry point for the Appertivo prospects Codex skill."""
import json

from django.core.management.base import BaseCommand

from apps.market_data.models import Venue
from apps.market_data.services.email_addresses import index_venue_emails
from apps.prospects import pipeline
from apps.prospects.scoring import score_venue


class Command(BaseCommand):
    help = "Find and qualify an Appertivo restaurant prospect. Stored data only; never sends email."

    def add_arguments(self, parser):
        parser.add_argument("--action", choices=("pipeline", "find", "inspect", "emails"), default="pipeline")
        parser.add_argument("--venue-id", type=int)
        parser.add_argument("--city", default="")
        parser.add_argument("--query", default="")
        parser.add_argument("--limit", type=int, default=10)
        parser.add_argument("--min-fit-score", type=int)
        parser.add_argument("--min-quality-score", type=int)
        parser.add_argument("--force", action="store_true", help="Refresh an editable draft from stored data.")
        parser.add_argument("--pretty", action="store_true")

    def handle(self, *args, **options):
        action = options["action"]
        venue_id = options.get("venue_id")
        if action == "pipeline":
            result = pipeline.run(
                venue_id=venue_id,
                city=options["city"],
                query=options["query"],
                limit=options["limit"],
                min_fit_score=options.get("min_fit_score"),
                min_quality_score=options.get("min_quality_score"),
                force=options["force"],
            )
        elif action == "find":
            rows = pipeline.ranked_candidates(city=options["city"], query=options["query"], limit=options["limit"])
            result = {"status": "ok", "candidates": [pipeline.serialize_candidate(venue, evaluation) for venue, evaluation in rows]}
        else:
            venue = Venue.objects.filter(pk=venue_id).first() if venue_id is not None else None
            if venue is None:
                result = {"status": "not_found", "message": "--venue-id is required and must identify a stored venue."}
            else:
                index_venue_emails(venue)
                evaluation = score_venue(venue, index_emails=False)
                if action == "emails":
                    result = {"status": "ok", "venue": pipeline.serialize_candidate(venue, evaluation), "emails": pipeline._email_rows(venue)}
                else:
                    result = {"status": "ok", "candidate": pipeline.serialize_candidate(venue, evaluation)}
        self.stdout.write(json.dumps(result, indent=2 if options["pretty"] else None, ensure_ascii=False, sort_keys=True))
