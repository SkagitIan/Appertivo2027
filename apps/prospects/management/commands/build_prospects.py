from django.core.management.base import BaseCommand

from apps.prospects import sweep


class Command(BaseCommand):
    help = "Draft prospects (preview page plus email) for restaurants we already know. Free: stored data only. Dry run by default; --run builds. Never sends anything."

    def add_arguments(self, parser):
        parser.add_argument("--run", action="store_true")
        parser.add_argument("--limit", type=int, default=200)

    def handle(self, *args, **options):
        self.stdout.write(str(sweep.run(limit=options["limit"], dry_run=not options["run"])))
