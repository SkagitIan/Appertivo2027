from django.contrib.auth.models import AbstractUser
from django.db import models

class User(AbstractUser):
    display_name = models.CharField(max_length=160, blank=True)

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



class ToolAccess(models.Model):
    class Tool(models.TextChoices):
        COMPETITIVE_ANALYSIS = "competitive_analysis", "Competitive Analysis"

    restaurant = models.ForeignKey(
        "restaurants.Restaurant", on_delete=models.CASCADE, related_name="tool_access"
    )
    tool = models.CharField(max_length=40, choices=Tool.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "tool"], name="unique_restaurant_tool_access"),
        ]

    def __str__(self):
        return f"{self.restaurant} · {self.get_tool_display()}"
