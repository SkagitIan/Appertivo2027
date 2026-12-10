"""Check saved review-analysis exports against the general quality rules (no database, no provider calls)."""
import json

from django.core.management.base import BaseCommand, CommandError

from apps.review_analysis.services.quality import check_export


class Command(BaseCommand):
    help = "Run quality checks on exported review-analysis JSON files. Exits with an error if any check fails at 'error' level."

    def add_arguments(self, parser):
        parser.add_argument("files", nargs="+")

    def handle(self, *args, files, **options):
        errors = 0
        for path in files:
            with open(path, encoding="utf-8") as fh:
                violations = check_export(json.load(fh))
            self.stdout.write(f"{path}: {len([v for v in violations if v['severity'] == 'error'])} errors, {len([v for v in violations if v['severity'] == 'warn'])} warnings")
            for v in violations:
                self.stdout.write(f"  [{v['severity']}] {v['rule']} - {v['where']}: {v['message']}")
            errors += sum(v["severity"] == "error" for v in violations)
        if errors:
            raise CommandError(f"{errors} quality errors")
