from django.core.management.base import BaseCommand, CommandError

from apps.competitive_analysis.models import AnalysisRun, ResearchJob
from apps.competitive_analysis.services.analysis import create_analysis_run, run_analysis


class Command(BaseCommand):
    help = "Create and run a Phase 2 competitive analysis from a completed Phase 1 research job."

    def add_arguments(self, parser):
        parser.add_argument("job_id", nargs="?", help="Research job UUID")
        parser.add_argument("--run", dest="run_id", help="Run an existing analysis UUID")
        parser.add_argument("--enable-ai", action="store_true", help="Enable explicitly configured review classification calls")
        parser.add_argument("--no-publish", action="store_true", help="Validate without publishing the result")

    def handle(self, *args, **options):
        if options["run_id"]:
            try:
                run = run_analysis(options["run_id"], publish=not options["no_publish"])
            except AnalysisRun.DoesNotExist as exc:
                raise CommandError("Analysis run was not found.") from exc
        else:
            if not options["job_id"]:
                raise CommandError("Provide a research job UUID or --run UUID.")
            try:
                job = ResearchJob.objects.get(pk=options["job_id"])
                run = create_analysis_run(job, configuration={"enable_ai": options["enable_ai"]})
                run = run_analysis(run.pk, publish=not options["no_publish"])
            except ResearchJob.DoesNotExist as exc:
                raise CommandError("Research job was not found.") from exc
        self.stdout.write(self.style.SUCCESS(f"Analysis {run.pk}: {run.get_status_display()}"))
        if run.error_summary:
            self.stdout.write(f"Validation or stage notes: {run.error_summary}")
