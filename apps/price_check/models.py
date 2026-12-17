from django.conf import settings
from django.db import models


class PriceMatch(models.Model):
    """One model pass that picks, for each of the restaurant's dishes, the rival dishes that match it (code then does the prices).
    Kept so an unchanged set of menus is never sent twice."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        RUNNING = "running", "Working"
        COMPLETE = "complete", "Done"
        FAILED = "failed", "Failed"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="price_matches")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    input_hash = models.CharField(max_length=64, db_index=True)  # prompt version + the menus text
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    answer = models.JSONField(default=dict, blank=True)
    approved = models.JSONField(default=dict, blank=True)
    second_answer = models.JSONField(null=True, blank=True)  # a second, independent pass; only matches both passes chose are used
    approx_input_tokens = models.PositiveIntegerField(default=0)
    ai_request_id = models.CharField(max_length=64, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]


class DishQuery(models.Model):
    """One "what do rivals charge for X?" search: the model picks the rival dishes that are the same kind of dish as the words typed,
    code reads the stored prices. Kept so an identical search over unchanged menus is never sent twice."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        RUNNING = "running", "Working"
        COMPLETE = "complete", "Done"
        FAILED = "failed", "Failed"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="dish_queries")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    text = models.CharField(max_length=120)
    notes = models.CharField(max_length=300, blank=True)
    input_hash = models.CharField(max_length=64, db_index=True)  # prompt version + rival menus + the words
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    answer = models.JSONField(default=dict, blank=True)
    removed = models.JSONField(default=list, blank=True)  # row ids the owner removed from the suggestions
    approx_input_tokens = models.PositiveIntegerField(default=0)
    ai_request_id = models.CharField(max_length=64, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]


class WatchedDish(models.Model):
    """A dish the owner wants to keep close at hand in the PriceGap watch list."""

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="watched_dishes")
    dish_name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "dish_name"]
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "dish_name"], name="price_watch_restaurant_dish"),
        ]


class MenuOpportunityRun(models.Model):
    """One saved, capped AI read of the owner's menu against the stored local market."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        RUNNING = "running", "Working"
        COMPLETE = "complete", "Done"
        FAILED = "failed", "Failed"

    class Mode(models.TextChoices):
        FIRST = "first", "First read"
        MORE = "more", "More ideas"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="menu_opportunity_runs")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="menu_opportunity_runs")
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.FIRST)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    prompt_version = models.CharField(max_length=40)
    input_hash = models.CharField(max_length=64, db_index=True)
    estimated_input_tokens = models.PositiveIntegerField(default=0)
    ai_calls = models.PositiveSmallIntegerField(default=0)
    reused_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    result = models.JSONField(default=dict, blank=True)
    usage = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class SavedOpportunity(models.Model):
    """An opportunity the owner wants to keep after a generated list changes."""

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="saved_opportunities")
    opportunity_key = models.CharField(max_length=180)
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=40, blank=True)
    category = models.CharField(max_length=120, blank=True)
    summary = models.TextField(blank=True)
    why_fit = models.TextField(blank=True)
    next_step = models.TextField(blank=True)
    evidence_ids = models.JSONField(default=list, blank=True)
    source_run = models.ForeignKey(MenuOpportunityRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="saved_opportunities")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "name"]
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "opportunity_key"], name="saved_opportunity_restaurant_key"),
        ]
