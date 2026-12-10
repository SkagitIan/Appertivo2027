import uuid

from django.conf import settings
from django.db import models


class SynthesisRun(models.Model):
    """One full-context analysis: a data pack of the whole market sent to a model in a single call, then checked in code."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subject = models.ForeignKey("market_data.Venue", on_delete=models.PROTECT, related_name="synthesis_runs")
    competitors = models.ManyToManyField("market_data.Venue", blank=True, related_name="+")
    organization = models.ForeignKey("accounts.Organization", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=80, blank=True)
    prompt_version = models.CharField(max_length=40, blank=True)
    pack_hash = models.CharField(max_length=64, blank=True, db_index=True)
    pack_text = models.TextField(blank=True)
    pack_sections = models.JSONField(default=dict, blank=True)  # {section: {chars, approx_tokens, rows}}
    estimated_input_tokens = models.PositiveIntegerField(default=0)
    ai_calls = models.PositiveIntegerField(default=0)
    cached_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    usage = models.JSONField(default=dict, blank=True)
    raw_output = models.JSONField(null=True, blank=True)
    workings = models.JSONField(default=list, blank=True)  # the cross-references the model listed before writing
    categories = models.JSONField(default=list, blank=True)  # validated per-category reports
    findings = models.JSONField(default=list, blank=True)  # validated
    dropped = models.JSONField(default=list, blank=True)  # [{reason, finding}]
    numbers_needed = models.JSONField(default=list, blank=True)
    data_gaps = models.JSONField(default=list, blank=True)
    notes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Synthesis of {self.subject} ({self.status})"
