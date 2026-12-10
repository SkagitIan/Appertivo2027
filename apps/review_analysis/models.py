import uuid

from django.conf import settings
from django.db import models


class ReviewAnalysisRun(models.Model):
    """One review analysis of a subject venue against its competitors. Reads stored reviews only."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETE = "complete", "Complete"
        PARTIAL = "partial", "Partial (some data missing)"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subject = models.ForeignKey("market_data.Venue", on_delete=models.PROTECT, related_name="review_analysis_runs")
    competitors = models.ManyToManyField("market_data.Venue", blank=True, related_name="+")
    organization = models.ForeignKey("accounts.Organization", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    review_provider = models.CharField(max_length=30, blank=True)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    ai_calls = models.PositiveIntegerField(default=0)
    notes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Review analysis of {self.subject} ({self.status})"


class ReviewExtraction(models.Model):
    """Marks one review as sent through signal extraction, even when it produced no signals."""

    run = models.ForeignKey(ReviewAnalysisRun, on_delete=models.CASCADE, related_name="extractions")
    review = models.ForeignKey("market_data.VenueReview", on_delete=models.CASCADE, related_name="signal_extractions")
    schema_version = models.CharField(max_length=20)
    prompt_version = models.CharField(max_length=60)
    input_hash = models.CharField(max_length=64, db_index=True)
    signal_count = models.PositiveIntegerField(default=0)
    dropped_signal_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "review"], name="unique_ra_extraction_per_run")]


class ReviewSignal(models.Model):
    class Topic(models.TextChoices):
        DISH = "dish", "Dish"
        FOOD_QUALITY = "food_quality", "Food quality"
        PORTION = "portion", "Portion"
        VALUE = "value", "Value"
        SERVICE = "service", "Service"
        WAIT = "wait", "Wait"
        ATMOSPHERE = "atmosphere", "Atmosphere"
        CLEANLINESS = "cleanliness", "Cleanliness"
        DRINKS = "drinks", "Drinks"
        DIETARY = "dietary", "Dietary"
        ACCESSIBILITY = "accessibility", "Accessibility"
        ORDER_ACCURACY = "order_accuracy", "Order accuracy"
        RESERVATION = "reservation", "Reservation"
        OCCASION = "occasion", "Occasion"
        REPEAT_VISIT = "repeat_visit", "Repeat visit"
        REQUEST = "request", "Request"
        OTHER = "other", "Other"

    class Sentiment(models.TextChoices):
        POSITIVE = "positive", "Positive"
        NEGATIVE = "negative", "Negative"
        MIXED = "mixed", "Mixed"
        NEUTRAL = "neutral", "Neutral"

    class Stance(models.TextChoices):
        PRAISE = "praise", "Praise"
        COMPLAINT = "complaint", "Complaint"
        REQUEST = "request", "Request"
        COMPARISON = "comparison", "Comparison"
        LOYALTY = "loyalty", "Loyalty"
        MENTION_ONLY = "mention_only", "Mention only"

    class Occasion(models.TextChoices):
        DATE_NIGHT = "date_night", "Date night"
        FAMILY = "family", "Family"
        CELEBRATION = "celebration", "Celebration"
        BUSINESS = "business", "Business"
        QUICK_MEAL = "quick_meal", "Quick meal"
        TAKEOUT = "takeout", "Takeout"
        DRINKS = "drinks", "Drinks"
        OTHER = "other", "Other"
        NOT_STATED = "not_stated", "Not stated"

    run = models.ForeignKey(ReviewAnalysisRun, on_delete=models.CASCADE, related_name="signals")
    review = models.ForeignKey("market_data.VenueReview", on_delete=models.CASCADE, related_name="signals")
    topic = models.CharField(max_length=30, choices=Topic.choices)
    target = models.CharField(max_length=240, blank=True)
    normalized_target = models.CharField(max_length=240, blank=True)
    sentiment = models.CharField(max_length=20, choices=Sentiment.choices)
    stance = models.CharField(max_length=20, choices=Stance.choices)
    occasion = models.CharField(max_length=20, choices=Occasion.choices, default=Occasion.NOT_STATED)
    evidence = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["run", "topic", "stance"])]


class VenueReviewSummary(models.Model):
    """Per-venue review intelligence, calculated in code from ReviewSignal rows."""

    run = models.ForeignKey(ReviewAnalysisRun, on_delete=models.CASCADE, related_name="summaries")
    venue = models.ForeignKey("market_data.Venue", on_delete=models.CASCADE, related_name="review_summaries")
    role = models.CharField(max_length=20)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    reviews_analyzed = models.PositiveIntegerField(default=0)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "venue"], name="unique_ra_venue_summary")]


class MarketReport(models.Model):
    """Cross-venue comparison: facts are calculated in code, findings are validated against them."""

    run = models.OneToOneField(ReviewAnalysisRun, on_delete=models.CASCADE, related_name="market_report")
    facts = models.JSONField(default=list)
    payload = models.JSONField(default=dict)
    menu_context = models.JSONField(default=dict, blank=True)  # menu/price/regional numbers and the facts given to the model
    ingredient_section = models.JSONField(default=dict, blank=True)  # code-only ingredient view (services/ingredients.py)
    rejected_findings = models.PositiveIntegerField(default=0)
    adjusted_findings = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
