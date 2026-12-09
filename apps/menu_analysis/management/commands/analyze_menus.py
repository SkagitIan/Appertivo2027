"""Link a venue's menu items to ingredients.

    python manage.py analyze_menus --venue ChIJ... --dry-run   # counts only, saves nothing
    python manage.py analyze_menus --venue ChIJ...

Step 1 is code only: no AI calls and no cost. Staff tool.
"""
import json

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from apps.market_data.models import Venue
from apps.menu_analysis.services.resolve import resolve_venue_menu


class Command(BaseCommand):
    help = "Match a venue's menu items to the master ingredient list (no AI calls)."

    def add_arguments(self, parser):
        parser.add_argument("--venue", required=True, help="Google Place ID or venue id.")
        parser.add_argument("--dry-run", action="store_true", help="Show counts without saving.")

    def handle(self, *args, venue, dry_run, **options):
        found = Venue.objects.filter(Q(google_place_id=venue) | (Q(pk=int(venue)) if venue.isdigit() else Q())).first()
        if found is None:
            raise CommandError(f"Venue {venue} not found.")
        counts = resolve_venue_menu(found, save=not dry_run)
        if counts is None:
            raise CommandError(f"{found.name} has no extracted menu yet.")
        self.stdout.write(json.dumps({"venue": found.name, "saved": not dry_run, **counts}, indent=2))
