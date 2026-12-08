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
