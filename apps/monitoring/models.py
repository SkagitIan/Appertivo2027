from django.conf import settings
from django.db import models


class MonitorCheck(models.Model):
    """One look at the neighbourhood for the monthly plan: the price list as it stood, and what changed since the last one.

    `snapshot` is the comparison as stored data showed it (dish, price, typical, range, who matched at what price). `delta` is computed in code
    from this snapshot and the previous complete one. A "baseline" check is the starting point: it makes no provider calls and has no delta."""

    class Kind(models.TextChoices):
        BASELINE = "baseline", "Starting point"
        WEEKLY = "weekly", "Weekly"
        ON_DEMAND = "on_demand", "Owner asked"

    class Status(models.TextChoices):
        RUNNING = "running", "Working"
        COMPLETE = "complete", "Done"
        FAILED = "failed", "Failed"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="monitor_checks")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    run = models.ForeignKey("market_data.AcquisitionRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    snapshot = models.JSONField(default=dict, blank=True)
    delta = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=300, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    owner_viewed_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.get_kind_display()} check {self.pk}"
