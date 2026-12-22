import json

from django.core.management.base import BaseCommand, CommandError
from django.test import override_settings

from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorEntry, CompetitorSet
from apps.market_data.services import competitors
from apps.restaurants.models import Restaurant


class Command(BaseCommand):
    help = ("Compare legacy and adaptive Google competitor discovery. Without --run this is a dry plan; "
            "--run makes the two explicitly budgeted discovery passes and prints overlap/cost metrics.")

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True)
        parser.add_argument("--run", action="store_true", help="Make both discovery passes; omitted means no provider calls.")

    def handle(self, *args, restaurant, run, **options):
        try:
            record = Restaurant.objects.select_related("venue", "organization").get(pk=restaurant)
        except Restaurant.DoesNotExist:
            raise CommandError("No such restaurant.")
        if record.venue is None or record.venue.latitude is None or record.venue.longitude is None:
            raise CommandError("The restaurant needs a Google venue with coordinates first.")

        strategy = competitors.sweep_strategy()
        queries, tiles = competitors.sweep_plan(record.venue)
        plan = {
            "restaurant": record.name,
            "strategies": ["legacy", "adaptive"],
            "current_strategy": strategy,
            "queries": len(queries),
            "tiles": len(tiles),
            "adaptive_initial_queries": min(len(queries), competitors._setting("PRICE_CHECK_DISCOVERY_MAX_QUERIES")),
            "legacy_request_ceiling": competitors._setting("PRICE_CHECK_SWEEP_REQUESTS"),
            "adaptive_target": competitors._setting("PRICE_CHECK_DISCOVERY_TARGET"),
            "adaptive_fallback_below": competitors._setting("PRICE_CHECK_DISCOVERY_FALLBACK_MIN"),
        }
        if not run:
            self.stdout.write(json.dumps({"dry_run": True, **plan}, indent=2, sort_keys=True))
            return

        results = {}
        for strategy_name in ("legacy", "adaptive"):
            with override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA,
                                                 "PRICE_CHECK_DISCOVERY_STRATEGY": strategy_name}):
                analysis_run = AcquisitionRun.objects.create(
                    organization=record.organization, restaurant=record, subject=record.venue,
                    kind=AcquisitionRun.Kind.PRICE, owner_review=True,
                )
                task = AcquisitionTask.objects.create(run=analysis_run, kind=AcquisitionTask.Kind.DISCOVER)
                competitors._sweep_first(analysis_run, record.venue, task, queue=False, force_refresh=True)
                competitor_set = analysis_run.competitor_set or CompetitorSet.objects.filter(
                    subject=record.venue, prompt_version=competitors.sweep_version(strategy_name),
                ).order_by("-created_at").first()
                entries = list(competitor_set.entries.filter(match_status=CompetitorEntry.MatchStatus.MATCHED).select_related("venue").order_by("rank")) if competitor_set else []
                results[strategy_name] = {
                    "run_id": analysis_run.pk,
                    "task_id": task.pk,
                    "candidates": len(entries),
                    "place_ids": [entry.venue.google_place_id for entry in entries if entry.venue],
                    "task_detail": task.detail,
                    "estimated_cost_usd": str(task.estimated_cost_usd) if task.estimated_cost_usd is not None else None,
                }

        legacy_ids = set(results["legacy"]["place_ids"])
        adaptive_ids = set(results["adaptive"]["place_ids"])
        results["comparison"] = {
            "overlap": len(legacy_ids & adaptive_ids),
            "legacy_only": len(legacy_ids - adaptive_ids),
            "adaptive_only": len(adaptive_ids - legacy_ids),
            "adaptive_recall_of_legacy": round(len(legacy_ids & adaptive_ids) / len(legacy_ids), 3) if legacy_ids else None,
        }
        self.stdout.write(json.dumps({"dry_run": False, **plan, "results": results}, indent=2, sort_keys=True))
