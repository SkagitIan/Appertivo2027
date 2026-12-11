from django.db import models


class ToolSelection(models.Model):
    """Which Appertivo tools an organization has chosen.

    This is a mock of the future Stripe purchase: `selected` records a paid tool the owner picked,
    and nothing is charged. `included` marks the free tools every account gets.
    """

    class Status(models.TextChoices):
        INCLUDED = "included", "Included (free)"
        SELECTED = "selected", "Selected (not charged)"

    class Source(models.TextChoices):
        ACCOUNT = "account", "Included with every account"
        SIGNUP_LINK = "signup_link", "Chosen from a signup link"
        SIGNUP_MODAL = "signup_modal", "Chosen in the tool picker"

    organization = models.ForeignKey("accounts.Organization", on_delete=models.CASCADE, related_name="tool_selections")
    tool_key = models.SlugField(max_length=40)
    status = models.CharField(max_length=20, choices=Status.choices)
    source = models.CharField(max_length=20, choices=Source.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "tool_key"], name="unique_tool_selection")]
        ordering = ["tool_key"]

    def __str__(self):
        return f"{self.organization} · {self.tool_key} · {self.status}"


class TrackedLink(models.Model):
    """A short link an owner shares (flyer QR code, social bio, receipt). Visits are counted, nothing personal is stored."""

    organization = models.ForeignKey("accounts.Organization", on_delete=models.CASCADE, related_name="tracked_links")
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    name = models.CharField(max_length=120)
    destination_url = models.URLField(max_length=2000)
    code = models.CharField(max_length=12, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class LinkClick(models.Model):
    """One visit to a tracked link. No IP address, user agent, or cookie is stored."""

    link = models.ForeignKey(TrackedLink, on_delete=models.CASCADE, related_name="clicks")
    clicked_at = models.DateTimeField(auto_now_add=True)
    source = models.CharField(max_length=40, blank=True, help_text="Optional label from ?src=, e.g. flyer or instagram.")

    class Meta:
        indexes = [models.Index(fields=["link", "clicked_at"])]
        ordering = ["-clicked_at"]


class Feedback(models.Model):
    """One owner reaction to a result (a report or a set of special ideas): helpful, or something looks wrong."""

    class Verdict(models.TextChoices):
        HELPFUL = "helpful", "Helpful"
        WRONG = "wrong", "Something looks wrong"
        UP = "up", "Thumbs up"
        DOWN = "down", "Thumbs down"

    organization = models.ForeignKey("accounts.Organization", on_delete=models.CASCADE, related_name="feedback")
    user = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    tool_key = models.SlugField(max_length=40)
    ref = models.CharField(max_length=60, blank=True, help_text="What it was about, e.g. the run id")
    verdict = models.CharField(max_length=10, choices=Verdict.choices)
    area = models.CharField(max_length=60, blank=True, help_text="Kind of thing rated, e.g. launch idea, pricing chart")
    subject = models.CharField(max_length=200, blank=True, help_text="What the thumb was about, e.g. a dish name or a report section")
    note = models.CharField(max_length=500, blank=True, help_text="Why, in the owner's words (optional)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "feedback"


class LifecycleEmail(models.Model):
    """A getting-started email that was sent to a user. One row per user and kind keeps each one-time."""

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="lifecycle_emails")
    kind = models.SlugField(max_length=30)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "kind"], name="one_lifecycle_email_per_kind")]
