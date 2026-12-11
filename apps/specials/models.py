from django.conf import settings
from django.db import models


class SpecialRequest(models.Model):
    """One ask for a special: the owner's ingredients and note, the candidates the model came up with and the judged result.

    Kept so the owner can come back to it and so identical asks are never re-sent. `ideas` holds every candidate, best first
    (the first is the recommended special), each with its scores."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        RUNNING = "running", "Working"
        COMPLETE = "complete", "Done"
        FAILED = "failed", "Failed"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="special_requests")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    ingredients = models.TextField()
    notes = models.CharField(max_length=300, blank=True)
    input_hash = models.CharField(max_length=64, db_index=True)
    ideas = models.JSONField(default=list, blank=True)  # [{name, description, price, why, uses, tags, scores, total, recommended, ...}] best first
    menu_source = models.CharField(max_length=10, blank=True)  # owner / website / "" (what the ideas were checked against)
    ai_request_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    prompt_version = models.CharField(max_length=30, blank=True)
    judge = models.JSONField(default=dict, blank=True)  # the second pass: verdict, watch-out, runner-up note
    trend_period = models.CharField(max_length=7, blank=True)  # which national trends brief was used ("" = none loaded)
    ai_calls = models.PositiveSmallIntegerField(default=0)
    usage = models.JSONField(default=dict, blank=True)
    estimated_input_chars = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)
    dismissed = models.BooleanField(default=False)  # the owner removed it from their list; still counts as "already suggested"
    image = models.BinaryField(null=True, blank=True, editable=False)  # one generated photo of the recommended special
    image_status = models.CharField(max_length=10, blank=True)  # "" none yet / pending / ready / failed
    image_prompt = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class SavedSpecial(models.Model):
    """A special the owner kept, with tags they can search by."""
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="saved_specials")
    request = models.ForeignKey(SpecialRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    uses = models.JSONField(default=list, blank=True)
    why = models.TextField(blank=True)
    tags = models.JSONField(default=list, blank=True)  # lower-case tags, at most MAX_TAGS
    created_at = models.DateTimeField(auto_now_add=True)

    MAX_TAGS = 8

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["restaurant", "name"], name="unique_saved_special_name")]
