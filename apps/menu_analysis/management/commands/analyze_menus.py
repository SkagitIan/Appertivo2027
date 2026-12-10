"""Link a venue's menu items to ingredients.

    python manage.py analyze_menus --venue ChIJ... --dry-run   # counts only, saves nothing
    python manage.py analyze_menus --venue ChIJ...

Code matching is free. Add --ai to also ask the model about items code could not resolve (paid, capped by
MENU_ANALYSIS_MAX_AI_CALLS; unchanged items are never sent twice). Staff tool.
"""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from apps.market_data.models import Venue
from apps.menu_analysis.services import ai_resolve
from apps.menu_analysis.services.resolve import resolve_venue_menu


class Command(BaseCommand):
    help = "Match a venue's menu items to the master ingredient list (no AI calls)."

    def add_arguments(self, parser):
        parser.add_argument("--venue", required=True, help="Google Place ID or venue id.")
        parser.add_argument("--dry-run", action="store_true", help="Show counts and planned AI calls without saving or calling the AI.")
        parser.add_argument("--ai", action="store_true", help="Also run the paid AI pass for items code could not resolve.")

    def handle(self, *args, venue, dry_run, ai, **options):
        found = Venue.objects.filter(Q(google_place_id=venue) | (Q(pk=int(venue)) if venue.isdigit() else Q())).first()
        if found is None:
            raise CommandError(f"Venue {venue} not found.")
        counts = resolve_venue_menu(found, save=not dry_run)
        if counts is None:
            raise CommandError(f"{found.name} has no extracted menu yet.")
        result = {"venue": found.name, "saved": not dry_run, **counts}
        if ai:
            if dry_run:
                # Dry run saved nothing, so plan from the code-step counts: unresolved and partial items would go to the AI.
                size = max(1, settings.MENU_ANALYSIS_BATCH_SIZE)
                need = counts["unresolved"] + counts["partial"]
                result["ai"] = {"items_needing_ai": need, "planned_ai_calls": -(-need // size) if need else 0, "call_cap": settings.MENU_ANALYSIS_MAX_AI_CALLS}
            else:
                try:
                    result["ai"] = ai_resolve.resolve_with_ai(found)
                except ai_resolve.MenuAICapExceeded as exc:
                    raise CommandError(str(exc))
        self.stdout.write(json.dumps(result, indent=2))
