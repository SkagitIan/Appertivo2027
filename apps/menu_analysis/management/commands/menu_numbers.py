"""Menu numbers for a venue and its competitors (no AI, no cost).

    python manage.py menu_numbers --venue ChIJ...                 # competitors from its newest competitor set
    python manage.py menu_numbers --venue ChIJ... --competitor ChIJ... --competitor ChIJ...
"""
import json

from django.core.management.base import BaseCommand, CommandError

from apps.market_data.models import CompetitorSet, Venue
from apps.menu_analysis.services.regional import regional_numbers
from apps.menu_analysis.services.numbers import market_numbers, venue_numbers


class Command(BaseCommand):
    help = "Print ingredient, category, allergen and price numbers for a venue's menu and the market. Free: no AI calls."

    def add_arguments(self, parser):
        parser.add_argument("--venue", required=True, help="Google Place ID or venue id of the subject.")
        parser.add_argument("--competitor", action="append", default=[], help="Competitor place ID; repeatable. Default: its newest competitor set.")
        parser.add_argument("--venue-only", action="store_true", help="Only the subject's own numbers, no comparison.")

    @staticmethod
    def set_competitors(subject):
        competitor_set = CompetitorSet.objects.filter(subject=subject).exclude(status=CompetitorSet.Status.FAILED).first()
        if competitor_set is None:
            return []
        entries = competitor_set.entries.filter(match_status="matched", venue__isnull=False).select_related("venue")
        return list({e.venue_id: e.venue for e in entries if e.venue_id != subject.pk}.values())

    def handle(self, *args, venue, competitor, venue_only, **options):
        subject = Venue.objects.filter(google_place_id=venue).first() or (Venue.objects.filter(pk=int(venue)).first() if venue.isdigit() else None)
        if subject is None:
            raise CommandError(f"No venue {venue}.")
        if venue_only:
            result = venue_numbers(subject)
        else:
            rivals = list(Venue.objects.filter(google_place_id__in=competitor)) if competitor else self.set_competitors(subject)
            result = market_numbers(subject, rivals)
            result["regional"] = regional_numbers(subject, rivals)
        self.stdout.write(json.dumps(result, indent=2, default=str))
