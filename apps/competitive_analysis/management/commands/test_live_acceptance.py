from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError

from apps.competitive_analysis.models import ResearchJob
from apps.competitive_analysis.services.policies import DataPolicyBlocked, require_provider_permission
from apps.competitive_analysis.services.research import run_research_job
from apps.restaurants.models import Restaurant


class Command(BaseCommand):
    help = "Dry-run or explicitly run the Skagit River Brewery Phase 1 acceptance test."

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="Make paid/provider requests. Omit for a no-call dry run.")
        parser.add_argument("--budget", help="Required finite USD limit for live requests.")
        parser.add_argument("--restaurant-id", type=int, help="Use an existing canonical restaurant record instead of name lookup.")

    def handle(self, *args, **options):
        if options["restaurant_id"]:
            restaurant = Restaurant.objects.filter(pk=options["restaurant_id"]).first()
        else:
            restaurant = Restaurant.objects.filter(name__icontains="Skagit River Brewery", city__icontains="Mount Vernon").first()
        if not restaurant:
            raise CommandError("Create or select the canonical Skagit River Brewery record first.")
        references = ["Temperate Habits Brewing", "The Porterhouse Pub", "District Brewing", "Gentlemen Gene's Pub", "Draft Pic's", "Farmstrong Brewing", "Cask & Cleaver"]
        if not options["live"]:
            self.stdout.write(f"Dry run only. Subject: {restaurant.name} ({restaurant.city}). Reference candidates are context only: {', '.join(references)}. No API or AI calls were made.")
            return
        try:
            budget = Decimal(options["budget"])
        except (TypeError, InvalidOperation):
            raise CommandError("Live mode requires --budget with a positive finite amount in USD.")
        if not budget.is_finite() or budget <= 0:
            raise CommandError("Live mode requires a positive finite USD budget.")
        for provider, permission in (("google_places", "allow_query"), ("google_places", "allow_store_content"), ("outscraper", "allow_store_content"), ("website", "allow_store_content")):
            try:
                require_provider_permission(provider, permission)
            except DataPolicyBlocked as exc:
                raise CommandError(str(exc)) from exc
        job = ResearchJob.objects.create(subject=restaurant, research_budget_usd=budget, configuration={"review_period_days": 90, "max_competitors": 8, "max_reviews": 100})
        job = run_research_job(job.pk)
        self.stdout.write(self.style.SUCCESS(f"{job.pk}: {job.status}; estimated provider spend=${job.estimated_cost_usd or '0'}"))
