import uuid

from django.conf import settings
from django.db import models


class ResearchJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        PARTIAL = "partial", "Partially completed"
        FAILED = "failed", "Failed"
        BLOCKED = "blocked", "Blocked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subject = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="research_jobs")
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    current_stage = models.CharField(max_length=60, blank=True)
    configuration = models.JSONField(default=dict, blank=True)
    research_budget_usd = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    actual_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    cost_unknown = models.BooleanField(default=False)
    coverage = models.JSONField(default=dict, blank=True)
    error_summary = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.subject.name} — {self.status}"


class WorkflowExecution(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        PARTIAL = "partial", "Partially completed"
        FAILED = "failed", "Failed"
        BLOCKED = "blocked", "Blocked"
        SKIPPED = "skipped", "Skipped"

    job = models.ForeignKey(ResearchJob, on_delete=models.CASCADE, related_name="executions")
    workflow_name = models.CharField(max_length=80)
    stage = models.PositiveSmallIntegerField()
    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.CASCADE)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    input_references = models.JSONField(default=list, blank=True)
    output_references = models.JSONField(default=list, blank=True)
    usage = models.JSONField(default=dict, blank=True)
    coverage = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["stage", "created_at"]
        constraints = [models.UniqueConstraint(fields=["job", "workflow_name", "restaurant"], name="unique_job_workflow_restaurant")]

    def __str__(self):
        return f"{self.workflow_name} ({self.status})"


class RestaurantProfile(models.Model):
    restaurant = models.OneToOneField("restaurants.Restaurant", on_delete=models.CASCADE, related_name="intelligence_profile")
    concept = models.CharField(max_length=160, blank=True)
    primary_cuisine = models.CharField(max_length=120, blank=True)
    secondary_cuisines = models.JSONField(default=list, blank=True)
    service_model = models.CharField(max_length=120, blank=True)
    price_position = models.CharField(max_length=80, blank=True)
    chain_status = models.CharField(max_length=40, blank=True)
    dna = models.JSONField(default=dict, blank=True)
    operations = models.JSONField(default=dict, blank=True)
    marketing = models.JSONField(default=dict, blank=True)
    digital_presence = models.JSONField(default=dict, blank=True)
    brand_positioning = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class RestaurantSource(models.Model):
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="intelligence_sources")
    source_type = models.CharField(max_length=40)
    provider = models.CharField(max_length=60, default="website")
    url = models.URLField()
    status = models.CharField(max_length=30, default="discovered")
    is_authoritative = models.BooleanField(default=False)
    metadata = models.JSONField(default=dict, blank=True)
    discovered_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["source_type", "url"]
        constraints = [models.UniqueConstraint(fields=["restaurant", "source_type", "url"], name="unique_restaurant_source_url")]


class MarketingActivity(models.Model):
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="marketing_activities")
    evidence = models.ForeignKey("competitive_analysis.EvidenceRecord", null=True, blank=True, on_delete=models.SET_NULL, related_name="marketing_activities")
    activity_type = models.CharField(max_length=50)
    title = models.CharField(max_length=240)
    description = models.TextField(blank=True)
    source_url = models.URLField(blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    recurrence = models.CharField(max_length=160, blank=True)
    terms = models.TextField(blank=True)
    status = models.CharField(max_length=30, default="observed")
    observed_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-observed_at"]


class EvidenceRecord(models.Model):
    class Classification(models.TextChoices):
        OBSERVED = "observed", "Observed"
        REPORTED = "reported", "Reported"
        CALCULATED = "calculated", "Calculated"
        INFERRED = "inferred", "Inferred"
        UNKNOWN = "unknown", "Unknown"

    class Verification(models.TextChoices):
        TRUE = "confirmed_true", "Confirmed true"
        FALSE = "confirmed_false", "Confirmed false"
        NOT_FOUND = "not_found", "Not found"
        NOT_COLLECTED = "not_collected", "Not collected"
        INACCESSIBLE = "inaccessible", "Source inaccessible"
        CONFLICTING = "conflicting", "Conflicting evidence"
        NOT_PERMITTED = "not_permitted", "Not permitted to retain"
        UNREVIEWED = "unreviewed", "Unreviewed"

    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.CASCADE, related_name="intelligence_evidence")
    provider = models.CharField(max_length=60)
    source_type = models.CharField(max_length=60, blank=True)
    source_url = models.URLField(blank=True)
    source_reference = models.CharField(max_length=255, blank=True)
    domain = models.CharField(max_length=40, blank=True)
    observed_at = models.DateTimeField()
    published_at = models.DateTimeField(null=True, blank=True)
    extraction_method = models.CharField(max_length=80, blank=True)
    classification = models.CharField(max_length=20, choices=Classification.choices, default=Classification.OBSERVED)
    verification_status = models.CharField(max_length=24, choices=Verification.choices, default=Verification.UNREVIEWED)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    fact_key = models.CharField(max_length=120, blank=True)
    fact_value = models.JSONField(null=True, blank=True)
    excerpt = models.TextField(blank=True)
    may_store_content = models.BooleanField(default=False)
    may_send_to_ai = models.BooleanField(default=False)
    may_show_in_report = models.BooleanField(default=False)
    may_retain_derived = models.BooleanField(default=False)
    attribution = models.CharField(max_length=300, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-observed_at"]


class DataCoverage(models.Model):
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="intelligence_coverage")
    job = models.ForeignKey(ResearchJob, null=True, blank=True, on_delete=models.CASCADE, related_name="coverage_records")
    domain = models.CharField(max_length=40)
    attempted = models.BooleanField(default=False)
    source_discovered = models.BooleanField(default=False)
    content_accessible = models.BooleanField(default=False)
    extraction_succeeded = models.BooleanField(default=False)
    required_fields_available = models.JSONField(default=list, blank=True)
    missing_fields = models.JSONField(default=list, blank=True)
    conflicting_fields = models.JSONField(default=list, blank=True)
    evidence_quality = models.CharField(max_length=40, blank=True)
    limitation = models.CharField(max_length=500, blank=True)
    freshness_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["restaurant", "job", "domain"], name="unique_restaurant_job_coverage")]


class CompetitorCandidate(models.Model):
    class Classification(models.TextChoices):
        DIRECT = "direct", "Direct"
        INDIRECT = "indirect", "Indirect"
        ASPIRATIONAL = "aspirational", "Aspirational"
        IRRELEVANT = "irrelevant", "Irrelevant"
        INSUFFICIENT = "insufficient_evidence", "Insufficient evidence"

    job = models.ForeignKey(ResearchJob, on_delete=models.CASCADE, related_name="candidates")
    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.SET_NULL, related_name="competitor_candidates")
    provider = models.CharField(max_length=60, default="google_places")
    external_id = models.CharField(max_length=255)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300, blank=True)
    distance_meters = models.PositiveIntegerField(null=True, blank=True)
    classification = models.CharField(max_length=30, choices=Classification.choices, default=Classification.INSUFFICIENT)
    rationale = models.TextField(blank=True)
    comparison_dimensions = models.JSONField(default=dict, blank=True)
    evidence = models.ManyToManyField(EvidenceRecord, blank=True, related_name="competitor_candidates")
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    content_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    may_retain_derived = models.BooleanField(default=False)
    selected = models.BooleanField(default=False)
    rejection_reason = models.CharField(max_length=300, blank=True)
    discovered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "provider", "external_id"], name="unique_candidate_per_job_provider_id")]


class Menu(models.Model):
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="intelligence_menus")
    source_evidence = models.ForeignKey(EvidenceRecord, null=True, blank=True, on_delete=models.SET_NULL, related_name="menus")
    name = models.CharField(max_length=200, blank=True)
    source_url = models.URLField(blank=True)
    sales_channel = models.CharField(max_length=40, default="unknown")
    currency = models.CharField(max_length=3, default="USD")
    version_label = models.CharField(max_length=120, blank=True)
    observed_at = models.DateTimeField()
    status = models.CharField(max_length=24, default="observed")
    extraction_method = models.CharField(max_length=80, blank=True)
    content_hash = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["-observed_at"]
        constraints = [models.UniqueConstraint(fields=["restaurant", "source_url", "sales_channel", "content_hash"], name="unique_menu_content_observation")]


class MenuItem(models.Model):
    menu = models.ForeignKey(Menu, on_delete=models.CASCADE, related_name="items")
    section = models.CharField(max_length=160, blank=True)
    original_name = models.TextField()
    normalized_category = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    product_type = models.CharField(max_length=100, blank=True)
    protein = models.CharField(max_length=80, blank=True)
    preparation = models.CharField(max_length=100, blank=True)
    base_price = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    size_or_quantity = models.CharField(max_length=120, blank=True)
    included_sides = models.JSONField(default=list, blank=True)
    optional_additions = models.JSONField(default=list, blank=True)
    modifiers = models.JSONField(default=list, blank=True)
    dietary_attributes = models.JSONField(default=list, blank=True)
    meal_period = models.CharField(max_length=80, blank=True)
    seasonal_availability = models.CharField(max_length=120, blank=True)
    extraction_confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    verification_status = models.CharField(max_length=24, default="unreviewed")
    duplicate_key = models.CharField(max_length=64, blank=True)
    conflict_flag = models.BooleanField(default=False)

    class Meta:
        ordering = ["section", "original_name"]
        constraints = [models.UniqueConstraint(fields=["menu", "duplicate_key"], condition=~models.Q(duplicate_key=""), name="unique_menu_item_key")]


class ReviewAcquisition(models.Model):
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="review_acquisitions")
    job = models.ForeignKey(ResearchJob, null=True, blank=True, on_delete=models.CASCADE, related_name="review_acquisitions")
    provider = models.CharField(max_length=60, default="outscraper")
    requested_start = models.DateField()
    requested_end = models.DateField()
    actual_earliest = models.DateField(null=True, blank=True)
    actual_latest = models.DateField(null=True, blank=True)
    reviews_retrieved = models.PositiveIntegerField(default=0)
    unique_reviews = models.PositiveIntegerField(default=0)
    text_reviews = models.PositiveIntegerField(default=0)
    collection_limit = models.PositiveIntegerField(default=0)
    pagination_status = models.CharField(max_length=40, default="unknown")
    appears_complete = models.BooleanField(default=False)
    status = models.CharField(max_length=24, default="pending")
    error_message = models.TextField(blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class RegionalMarket(models.Model):
    name = models.CharField(max_length=200)
    geography_type = models.CharField(max_length=80)
    geography_reference = models.CharField(max_length=200, blank=True)
    boundary = models.JSONField(null=True, blank=True)
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    statistics = models.JSONField(default=dict, blank=True)
    evidence = models.ManyToManyField(EvidenceRecord, blank=True, related_name="regional_markets")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["name", "geography_type", "publication_year"], name="unique_regional_market_year")]


class AnalysisRun(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        PARTIAL = "partial", "Partially completed"
        BLOCKED = "blocked", "Blocked"
        FAILED = "failed", "Failed"
        PUBLISHED = "published", "Published"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    research_job = models.ForeignKey(ResearchJob, on_delete=models.CASCADE, related_name="analysis_runs")
    subject = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="analysis_runs")
    market = models.ForeignKey(RegionalMarket, null=True, blank=True, on_delete=models.SET_NULL, related_name="analysis_runs")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    configuration = models.JSONField(default=dict, blank=True)
    competitor_cohort = models.JSONField(default=list, blank=True)
    frozen_input_summary = models.JSONField(default=dict, blank=True)
    effective_observation_date = models.DateField(null=True, blank=True)
    review_start = models.DateField(null=True, blank=True)
    review_end = models.DateField(null=True, blank=True)
    taxonomy_version = models.CharField(max_length=80, default="reviews-v1")
    algorithm_version = models.CharField(max_length=80, default="analysis-v1")
    prompt_versions = models.JSONField(default=dict, blank=True)
    model_versions = models.JSONField(default=dict, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    actual_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    cost_unknown = models.BooleanField(default=False)
    coverage = models.JSONField(default=dict, blank=True)
    validation_errors = models.JSONField(default=list, blank=True)
    error_summary = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.subject.name} analysis - {self.status}"


class AnalysisInput(models.Model):
    class Availability(models.TextChoices):
        ELIGIBLE = "eligible", "Eligible"
        STALE = "stale", "Stale"
        EXPIRED = "expired", "Expired"
        UNAVAILABLE = "unavailable", "Unavailable"
        NOT_PERMITTED = "not_permitted", "Not permitted"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="inputs")
    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.CASCADE)
    input_type = models.CharField(max_length=50)
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=100)
    version_reference = models.CharField(max_length=255, blank=True)
    source_references = models.JSONField(default=list, blank=True)
    availability = models.CharField(max_length=20, choices=Availability.choices, default=Availability.ELIGIBLE)
    observed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "input_type", "object_type", "object_id"], name="unique_analysis_input_reference")]


class AnalysisStage(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        PARTIAL = "partial", "Partially completed"
        BLOCKED = "blocked", "Blocked"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="stages")
    name = models.CharField(max_length=80)
    stage_order = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    dependencies = models.JSONField(default=list, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    input_references = models.JSONField(default=list, blank=True)
    output_references = models.JSONField(default=list, blank=True)
    errors = models.JSONField(default=list, blank=True)
    coverage = models.JSONField(default=dict, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    actual_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["stage_order", "created_at"]
        constraints = [models.UniqueConstraint(fields=["run", "name"], name="unique_analysis_stage")]


class Metric(models.Model):
    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="metrics")
    domain = models.CharField(max_length=50)
    key = models.CharField(max_length=100)
    label = models.CharField(max_length=200, blank=True)
    value_decimal = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    value_text = models.CharField(max_length=500, blank=True)
    is_unknown = models.BooleanField(default=False)
    numerator = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    denominator = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    aggregation_method = models.CharField(max_length=100, blank=True)
    eligible_cohort = models.CharField(max_length=160, blank=True)
    units = models.CharField(max_length=40, blank=True)
    source_references = models.JSONField(default=list, blank=True)
    rounding = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "domain", "key", "eligible_cohort"], name="unique_analysis_metric")]


class Finding(models.Model):
    class Classification(models.TextChoices):
        STRENGTH = "strength", "Strength"
        WEAKNESS = "weakness", "Weakness"
        OPPORTUNITY = "opportunity", "Opportunity"
        THREAT = "threat", "Threat"
        NEUTRAL = "neutral", "Neutral observation"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        VALIDATED = "validated", "Validated"
        PUBLISHED = "published", "Published"
        UNSUPPORTED = "unsupported", "Unsupported"
        STALE = "stale", "Stale"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="findings")
    domain = models.CharField(max_length=50)
    title = models.CharField(max_length=240)
    description = models.TextField()
    classification = models.CharField(max_length=20, choices=Classification.choices, default=Classification.NEUTRAL)
    subject_metric = models.ForeignKey(Metric, null=True, blank=True, on_delete=models.SET_NULL, related_name="subject_findings")
    benchmark_metric = models.ForeignKey(Metric, null=True, blank=True, on_delete=models.SET_NULL, related_name="benchmark_findings")
    units = models.CharField(max_length=40, blank=True)
    population = models.CharField(max_length=160, blank=True)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    sample_size = models.PositiveIntegerField(null=True, blank=True)
    denominator = models.PositiveIntegerField(null=True, blank=True)
    coverage = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    evidence_references = models.JSONField(default=list, blank=True)
    limitations = models.JSONField(default=list, blank=True)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    business_implication = models.TextField(blank=True)
    analysis_version = models.CharField(max_length=80, default="analysis-v1")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    validation_errors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["domain", "-confidence", "created_at"]


class Recommendation(models.Model):
    class Effort(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        UNKNOWN = "unknown", "Unknown"

    class Urgency(models.TextChoices):
        NOW = "now", "Now"
        SOON = "soon", "Soon"
        LATER = "later", "Later"
        UNKNOWN = "unknown", "Unknown"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="recommendations")
    title = models.CharField(max_length=240)
    action = models.TextField()
    rationale = models.TextField()
    expected_qualitative_impact = models.TextField(blank=True)
    effort = models.CharField(max_length=20, choices=Effort.choices, default=Effort.UNKNOWN)
    urgency = models.CharField(max_length=20, choices=Urgency.choices, default=Urgency.UNKNOWN)
    prerequisites = models.JSONField(default=list, blank=True)
    validation_required = models.JSONField(default=list, blank=True)
    proposed_measurement = models.TextField(blank=True)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=0)
    evidence_references = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, default="draft")
    created_at = models.DateTimeField(auto_now_add=True)
    findings = models.ManyToManyField(Finding, blank=True, related_name="recommendations")

    class Meta:
        ordering = ["priority", "-confidence", "created_at"]


class ProductMatch(models.Model):
    class MatchType(models.TextChoices):
        EXACT = "exact", "Exact"
        COMPARABLE = "comparable", "Comparable"
        PARTIAL = "partial", "Partial"
        UNSUITABLE = "unsuitable", "Unsuitable"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="product_matches")
    subject_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="subject_product_matches")
    competitor_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="competitor_product_matches")
    competitor = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="product_matches")
    match_type = models.CharField(max_length=20, choices=MatchType.choices)
    rationale = models.TextField(blank=True)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    exclusions = models.JSONField(default=list, blank=True)
    subject_price = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    competitor_price = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    source_references = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "subject_item", "competitor_item"], name="unique_product_match")]


class ReviewTopicClassification(models.Model):
    class Sentiment(models.TextChoices):
        POSITIVE = "positive", "Positive"
        NEGATIVE = "negative", "Negative"
        MIXED = "mixed", "Mixed"
        NEUTRAL = "neutral", "Neutral"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="review_classifications")
    review = models.ForeignKey("restaurants.Review", on_delete=models.CASCADE, related_name="analysis_topics")
    topic = models.CharField(max_length=60)
    subtopic = models.CharField(max_length=100, blank=True)
    sentiment = models.CharField(max_length=20, choices=Sentiment.choices)
    mentioned_product = models.CharField(max_length=240, blank=True)
    explicit_request = models.TextField(blank=True)
    service_channel = models.CharField(max_length=100, blank=True)
    occasion = models.CharField(max_length=100, blank=True)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    evidence_references = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "review", "topic"], name="unique_review_topic_classification")]


class DemandSignal(models.Model):
    class SupplyStatus(models.TextChoices):
        CONFIRMED_ABSENT = "confirmed_absent", "Confirmed absent"
        OBSERVED = "observed", "Observed"
        NOT_FOUND = "not_found", "Not found"
        NOT_COLLECTED = "not_collected", "Not collected"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="demand_signals")
    request_text = models.TextField()
    normalized_request = models.CharField(max_length=240)
    category = models.CharField(max_length=100, blank=True)
    signal_type = models.CharField(max_length=30, default="new_offering")
    unique_review_count = models.PositiveIntegerField(default=0)
    restaurant_count = models.PositiveIntegerField(default=0)
    supply_status = models.CharField(max_length=30, choices=SupplyStatus.choices, default=SupplyStatus.NOT_COLLECTED)
    evidence_references = models.JSONField(default=list, blank=True)
    limitations = models.JSONField(default=list, blank=True)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    classification = models.CharField(max_length=30, default="hypothesis")
    created_at = models.DateTimeField(auto_now_add=True)


class ReviewExtraction(models.Model):
    """Marks one review as sent through signal extraction, even when it produced no signals."""

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="review_extractions")
    review = models.ForeignKey("restaurants.Review", on_delete=models.CASCADE, related_name="signal_extractions")
    schema_version = models.CharField(max_length=20)
    prompt_version = models.CharField(max_length=60)
    input_hash = models.CharField(max_length=64, db_index=True)
    signal_count = models.PositiveIntegerField(default=0)
    dropped_signal_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "review"], name="unique_review_extraction_per_run")]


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

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="review_signals")
    review = models.ForeignKey("restaurants.Review", on_delete=models.CASCADE, related_name="signals")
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


class RestaurantReviewSummary(models.Model):
    """Per-restaurant review intelligence, calculated in code from ReviewSignal rows."""

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="review_summaries")
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="review_summaries")
    role = models.CharField(max_length=20)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    reviews_analyzed = models.PositiveIntegerField(default=0)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "restaurant"], name="unique_restaurant_review_summary")]


class MarketReviewReport(models.Model):
    """Cross-restaurant review comparison: facts are calculated in code, findings are validated against them."""

    run = models.OneToOneField(AnalysisRun, on_delete=models.CASCADE, related_name="market_review_report")
    facts = models.JSONField(default=list)
    payload = models.JSONField(default=dict)
    rejected_findings = models.PositiveIntegerField(default=0)
    adjusted_findings = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
