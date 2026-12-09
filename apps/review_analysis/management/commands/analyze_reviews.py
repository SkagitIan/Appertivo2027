"""Analyze stored reviews for a venue against its competitors.

    python manage.py analyze_reviews --venue ChIJ... --dry-run   # counts and planned AI calls, no calls
    python manage.py analyze_reviews --venue ChIJ...             # makes paid AI calls

Reads reviews already collected by market data acquisition. Staff tool only.
"""
import json

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from apps.market_data.models import Venue
from apps.review_analysis.services import runner


def _venue(value):
    query = Q(google_place_id=value) | (Q(pk=int(value)) if value.isdigit() else Q())
    venue = Venue.objects.filter(query).first()
    if venue is None:
        raise CommandError(f"Venue {value} not found (use a Google Place ID or venue id).")
    return venue


class Command(BaseCommand):
    help = "Extract review signals and compare a venue with its competitors. Makes paid AI calls unless --dry-run."

    def add_arguments(self, parser):
        parser.add_argument("--venue", required=True, help="Subject Google Place ID or venue id.")
        parser.add_argument("--competitor", action="append", default=[], help="Competitor Google Place ID or venue id (repeatable). Default: the subject's latest competitor set.")
        parser.add_argument("--provider", default="", help="AI provider override (default openai).")
        parser.add_argument("--dry-run", action="store_true", help="Show review counts and planned AI calls; make no calls.")

    def handle(self, *args, venue, competitor, provider, dry_run, **options):
        subject = _venue(venue)
        competitors = [_venue(value) for value in competitor] or runner.competitors_from_latest_set(subject)
        if not competitors:
            raise CommandError("No competitors: pass --competitor or run market data acquisition first.")
        run = runner.create_run(subject, competitors, provider=provider)
        if dry_run:
            self.stdout.write(json.dumps(runner.plan_run(run), indent=2))
            run.delete()
            return
        run = runner.run_review_analysis(run)
        report = getattr(run, "market_report", None)
        self.stdout.write(json.dumps({
            "run": str(run.pk), "status": run.status, "ai_calls": run.ai_calls, "notes": run.notes,
            "findings": len(report.payload["market_findings"]) if report else 0,
            "opportunities": len(report.payload["subject_opportunities"]) if report else 0,
        }, indent=2))
