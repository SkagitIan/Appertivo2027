from django.core.management.base import BaseCommand, CommandError

from apps.competitive_analysis.models import ResearchJob
from apps.competitive_analysis.services.research import run_research_job


class Command(BaseCommand):
    help = "Run one pending restaurant intelligence job outside an HTTP request."

    def add_arguments(self, parser):
        parser.add_argument("job_id")
        parser.add_argument("--live", action="store_true", help="Allow provider and AI requests after configured safeguards pass.")

    def handle(self, *args, **options):
        existing = ResearchJob.objects.filter(pk=options["job_id"]).first()
        if not existing:
            raise CommandError("Research job was not found.")
        if not options["live"]:
            self.stdout.write(f"Dry run: job {existing.pk} for {existing.subject.name}; budget=${existing.research_budget_usd or 'not set'}; configured estimate=${existing.estimated_cost_usd or '0'}; no providers called. Use --live to run after configuring provider permissions and prices.")
            return
        if existing.research_budget_usd is None or existing.research_budget_usd <= 0:
            raise CommandError("A finite positive research budget is required for live execution.")
        try:
            job = run_research_job(options["job_id"])
        except ResearchJob.DoesNotExist as exc:
            raise CommandError("Research job was not found.") from exc
        self.stdout.write(self.style.SUCCESS(f"{job.pk}: {job.status}; stage={job.current_stage}"))
        if job.error_summary:
            self.stdout.write(job.error_summary)
