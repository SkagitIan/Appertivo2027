from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.competitive_analysis.models import CompetitorCandidate, EvidenceRecord, MarketingActivity, Menu, RestaurantSource, ReviewAcquisition
from apps.integrations.models import IntegrationRequest
from apps.restaurants.models import PlaceSnapshot, Restaurant, Review


class Command(BaseCommand):
    help = "Remove expired restaurant intelligence and provider response content."

    def handle(self, *args, **options):
        now = timezone.now()
        expired_evidence = EvidenceRecord.objects.filter(expires_at__lte=now)
        expired_menus = Menu.objects.filter(source_evidence__in=expired_evidence)
        menus_deleted, _ = expired_menus.delete()
        evidence_deleted, _ = expired_evidence.delete()
        expired_candidates = CompetitorCandidate.objects.filter(content_expires_at__lte=now)
        candidate_count = 0
        for candidate in expired_candidates.iterator():
            candidate.name = ""
            candidate.address = ""
            candidate.content_expires_at = None
            if not candidate.may_retain_derived:
                candidate.classification = CompetitorCandidate.Classification.INSUFFICIENT
                candidate.rationale = ""
                candidate.comparison_dimensions = {}
                candidate.confidence = None
                candidate.selected = False
                candidate.rejection_reason = ""
            candidate.save()
            candidate_count += 1
        snapshot_count, _ = PlaceSnapshot.objects.filter(retention_expires_at__lte=now).delete()
        source_count, _ = RestaurantSource.objects.filter(expires_at__lte=now).delete()
        marketing_count, _ = MarketingActivity.objects.filter(expires_at__lte=now).delete()
        restaurant_count = 0
        for restaurant in Restaurant.objects.filter(provider_data_expires_at__lte=now).iterator():
            managed_fields = list(restaurant.provider_managed_fields)
            for field in managed_fields:
                if field in {"name", "address", "phone", "website", "latitude", "longitude"}:
                    setattr(restaurant, field, None if field in {"latitude", "longitude"} else "")
            restaurant.provider_managed_fields = []
            restaurant.provider_data_expires_at = None
            restaurant.save(update_fields=[*managed_fields, "provider_managed_fields", "provider_data_expires_at", "updated_at"])
            restaurant_count += 1
        review_count, _ = Review.objects.filter(content_expires_at__lte=now).delete()
        acquisition_count, _ = ReviewAcquisition.objects.filter(expires_at__lte=now).delete()
        logs = IntegrationRequest.objects.filter(retention_expires_at__lte=now).exclude(raw_response={})
        log_count = logs.update(raw_response={})
        self.stdout.write(f"Purged {evidence_deleted} evidence records, {menus_deleted} menus, {candidate_count} expired candidate records, {snapshot_count} place snapshots, {source_count} source records, {marketing_count} marketing activities, {restaurant_count} provider-managed restaurant profiles, {review_count} reviews, {acquisition_count} review coverage records, and cleared {log_count} expired integration payloads.")
