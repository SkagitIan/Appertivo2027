
from django.db import models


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
