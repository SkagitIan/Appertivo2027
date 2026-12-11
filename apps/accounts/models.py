from django.contrib.auth.models import AbstractUser
from django.db import models

class User(AbstractUser):
    display_name = models.CharField(max_length=160, blank=True)
    # Set from the unsubscribe link in onboarding emails. Account emails (password reset, report ready) always send.
    lifecycle_emails_off = models.BooleanField(default=False)

    def __str__(self):
        return self.display_name or self.get_username()

class Organization(models.Model):
    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="created_organizations")

    def __str__(self):
        return self.name

class OrganizationMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        MEMBER = "member", "Member"
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="organization_memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "user"], name="unique_organization_member")]



class RateLimitHit(models.Model):
    """One counted attempt at a rate-limited action (see ratelimit.py). Old rows are purged by the retention command."""
    scope = models.CharField(max_length=40)
    key = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["scope", "key", "created_at"])]


class ContactMessage(models.Model):
    """A note sent from the public /contact/ form. Kept so nothing is lost if the email fails; staff read it in Django admin."""

    class Topic(models.TextChoices):
        QUESTION = "question", "A question"
        FEEDBACK = "feedback", "Feedback or an idea"
        WRONG = "wrong", "A result looks wrong"
        DATA = "data", "My data (download or delete)"
        OTHER = "other", "Something else"

    name = models.CharField(max_length=100)
    email = models.EmailField()
    topic = models.CharField(max_length=12, choices=Topic.choices, default=Topic.QUESTION)
    message = models.TextField(max_length=3000)
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    emailed = models.BooleanField(default=False)
    handled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
