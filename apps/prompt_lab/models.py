import uuid

from django.conf import settings
from django.db import models


class LabRun(models.Model):
    """One prompt experiment: a prompt plus a context, sent in a single capped call, with the answer kept for reading and comparing."""

    class Status(models.TextChoices):
        PENDING = "pending", "Queued"
        RUNNING = "running", "Running"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    class Schema(models.TextChoices):
        NONE = "none", "Free text (no schema)"
        OPEN = "open", "Open findings (what the report cards use)"
        FULL = "full", "Full analysis (workings, categories, findings)"
        CUSTOM = "custom", "Custom JSON schema"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    label = models.CharField(max_length=120, blank=True)
    note = models.TextField(blank=True)  # what was changed and why
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # Context: where the text came from. venue + competitor_ids let the answer be checked against the pack's row ids.
    context_source = models.CharField(max_length=200, blank=True)
    venue = models.ForeignKey("market_data.Venue", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    competitor_ids = models.JSONField(default=list, blank=True)
    context_text = models.TextField(blank=True)
    context_hash = models.CharField(max_length=64, blank=True)
    # The prompt. The message sent is `instruction` followed by the context (or the context placed at {context}).
    system_prompt = models.TextField(blank=True)
    instruction = models.TextField(blank=True)
    schema_key = models.CharField(max_length=10, choices=Schema.choices, default=Schema.NONE)
    custom_schema = models.JSONField(null=True, blank=True)
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=80, blank=True)
    max_output_tokens = models.PositiveIntegerField(default=16000)
    reasoning_effort = models.CharField(max_length=10, blank=True)  # '', low, medium or high; reasoning tokens count against the output limit
    input_hash = models.CharField(max_length=64, blank=True, db_index=True)  # everything that decides the answer
    estimated_input_tokens = models.PositiveIntegerField(default=0)
    ai_calls = models.PositiveIntegerField(default=0)
    cached_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    output_text = models.TextField(blank=True)
    output_json = models.JSONField(null=True, blank=True)
    checked = models.JSONField(null=True, blank=True)  # {"kept": [...], "dropped": [{reason, finding}]} for findings schemas
    usage = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.label or f"Experiment {str(self.pk)[:8]}"
