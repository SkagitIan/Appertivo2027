from django.core.management.base import BaseCommand, CommandError

from apps.market_data.models import Venue
from apps.market_data.services import backfill


class Command(BaseCommand):
    help = "Backfill one venue's Google reviews with text for a longer window. One paid Outscraper request, capped. --dry-run spends nothing."

    def add_arguments(self, parser):
        parser.add_argument("--venue", required=True, help="Google place ID")
        parser.add_argument("--days", type=int, default=None)
        parser.add_argument("--limit", type=int, default=None, help="reviews to request (never above MARKET_DATA_BACKFILL_MAX_REVIEWS)")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, venue, days, limit, dry_run, **options):
        try:
            v = Venue.objects.get(google_place_id=venue)
        except Venue.DoesNotExist as exc:
            raise CommandError(f"No venue with place ID {venue}.") from exc
        info = backfill.plan(v, days, limit)
        self.stdout.write(f"{info['venue']}: reviews with text from {info['start']} to {info['end']}; request cap {info['review_cap']}; {info['stored_in_window']} already stored in that window; "
                          f"estimated cost {info['estimated_cost_usd'] or 'unknown (OUTSCRAPER_ESTIMATED_COST_USD not set)'}; planned calls {info['calls']}.")
        if info["blocked"]:
            self.stdout.write(self.style.WARNING("A request for this venue was sent in the last 15 minutes; it would be refused."))
        if dry_run:
            self.stdout.write("Dry run: nothing was requested.")
            return
        try:
            result = backfill.run_backfill(v, days, limit)
        except backfill.BackfillRefused as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Received {result['received']} reviews with text ({result['new']} new)."))
