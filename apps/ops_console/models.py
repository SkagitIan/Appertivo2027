from django.db import models


class Repair(models.Model):
    issue = models.CharField(max_length=24)
    release = models.CharField(max_length=40)
    report = models.TextField()
    created = models.DateTimeField(auto_now_add=True)
    github_number = models.PositiveIntegerField(null=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=["issue", "release"], name="unique_sentry_release"),
        )
