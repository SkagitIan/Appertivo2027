from django.core.management.base import BaseCommand

from apps.menu_analysis.seed import load_seed


class Command(BaseCommand):
    help = "Load the starter ingredient vocabulary. Safe to run again; existing ingredients are not changed."

    def handle(self, *args, **options):
        self.stdout.write(f"Added {load_seed()} ingredients.")
