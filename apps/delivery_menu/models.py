from django.db import models


class MenuAnalysis(models.Model):
    class Status(models.TextChoices):
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="delivery_menu_analyses")
    menu = models.ForeignKey("competitive_analysis.Menu", on_delete=models.PROTECT, related_name="delivery_analyses", null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.COMPLETE)
    assumptions = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ItemRecommendation(models.Model):
    class Decision(models.TextChoices):
        KEEP = "keep", "Keep"
        BUNDLE = "bundle", "Bundle"
        FIX = "fix", "Fix"
        REMOVE = "remove", "Remove"

    analysis = models.ForeignKey(MenuAnalysis, on_delete=models.CASCADE, related_name="recommendations")
    menu_item = models.ForeignKey("competitive_analysis.MenuItem", on_delete=models.PROTECT, related_name="delivery_recommendations", null=True, blank=True)
    item_index = models.PositiveIntegerField()
    name = models.CharField(max_length=300)
    category = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    decision = models.CharField(max_length=20, choices=Decision.choices)
    score = models.IntegerField(default=0)
    estimated_contribution = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=500)
    included = models.BooleanField(default=True)
    proposed_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)


class DeliveryMenuPlan(models.Model):
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="delivery_menu_plans")
    analysis = models.ForeignKey(MenuAnalysis, on_delete=models.PROTECT, related_name="plans")
    approved_at = models.DateTimeField(auto_now_add=True)


class DeliveryMenuPlanItem(models.Model):
    plan = models.ForeignKey(DeliveryMenuPlan, on_delete=models.CASCADE, related_name="items")
    recommendation = models.ForeignKey(ItemRecommendation, on_delete=models.PROTECT)
    included = models.BooleanField(default=True)
    final_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    position = models.PositiveIntegerField(default=0)
    bundle_note = models.CharField(max_length=300, blank=True)
