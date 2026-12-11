from django.core.management.base import BaseCommand

from apps.workspace.lifecycle import send_due


class Command(BaseCommand):
    help = "Getting-started emails. Without --run it only lists who would be emailed (nothing is sent)."

    def add_arguments(self, parser):
        parser.add_argument("--run", action="store_true", help="actually send")

    def handle(self, *args, **options):
        handled = send_due(dry_run=not options["run"])
        for email, kind in handled:
            self.stdout.write(f"{'sent' if options['run'] else 'would send'} {kind} -> {email[:2]}***@{email.split('@')[-1]}")
        self.stdout.write(f"{len(handled)} email(s) {'sent' if options['run'] else 'due'}.")
