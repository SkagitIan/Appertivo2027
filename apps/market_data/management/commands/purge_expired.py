from django.core.management.base import BaseCommand

from apps.market_data.maintenance import purge_expired


class Command(BaseCommand):
    help = "Delete expired provider payloads and rate-limit rows. --reviews also deletes venue reviews past their retention date (thins old reports)."

    def add_arguments(self, parser):
        parser.add_argument("--reviews", action="store_true")

    def handle(self, *args, **options):
        self.stdout.write(str(purge_expired(reviews=options["reviews"])))
