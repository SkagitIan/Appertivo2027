from django.core.management.base import BaseCommand

from apps.market_data.services import trends


class Command(BaseCommand):
    help = "Preview (default) or run (--run, one paid web-search call) the national food-trends refresh. --force ignores a fresh profile."

    def add_arguments(self, parser):
        parser.add_argument("--run", action="store_true")
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **options):
        info = trends.plan()
        self.stdout.write(f"Period {info['period']}: fresh profile {'from ' + str(info['fresh_from']) if info['fresh'] else 'none'}; planned AI calls: "
                          f"{0 if info['fresh'] and not options['force'] else 1} (output cap {info['max_output_tokens']} tokens, cached {info['cache_days']} days)")
        if not options["run"]:
            return
        profile = trends.refresh(force=options["force"])
        self.stdout.write(f"{len(profile.findings)} trends saved ({sum(1 for t in profile.findings if t['basis'] == 'sourced')} sourced).")
