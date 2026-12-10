from django.db import models
from django.db.models import Q


class Ingredient(models.Model):
    """One canonical ingredient. `parent` rolls varieties up (dungeness crab -> crab)."""

    class Category(models.TextChoices):
        PROTEIN = "protein", "Meat and poultry"
        SEAFOOD = "seafood", "Fish and shellfish"
        DAIRY = "dairy", "Dairy and egg"
        PRODUCE = "produce", "Vegetables"
        FRUIT = "fruit", "Fruit"
        GRAIN = "grain", "Grains, bread and pasta"
        LEGUME = "legume", "Beans and legumes"
        NUT_SEED = "nut_seed", "Nuts and seeds"
        HERB_SPICE = "herb_spice", "Herbs and spices"
        SAUCE = "sauce", "Sauces and condiments"
        SWEET = "sweet", "Sweeteners and sweets"
        DRINK = "drink", "Drinks"
        OTHER = "other", "Other"

    name = models.CharField(max_length=80, unique=True)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    allergens = models.JSONField(default=list, blank=True)
    source = models.CharField(max_length=20, default="seed")  # seed, ai or staff
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return self.name

    @property
    def root(self):
        node = self
        while node.parent_id:
            node = node.parent
        return node


class IngredientAlias(models.Model):
    ingredient = models.ForeignKey(Ingredient, on_delete=models.CASCADE, related_name="aliases")
    alias = models.CharField(max_length=80, unique=True)

    def __str__(self):
        return self.alias


class DishIngredient(models.Model):
    class Role(models.TextChoices):
        MAIN = "main", "Main"
        SUPPORTING = "supporting", "Supporting"
        SAUCE = "sauce", "Sauce"

    class Provenance(models.TextChoices):
        LISTED = "listed", "Listed on the menu"
        DESCRIBED = "described", "In the name or description"
        INFERRED = "inferred", "Inferred (unverified)"

    venue = models.ForeignKey("market_data.Venue", on_delete=models.CASCADE, related_name="dish_ingredients")
    venue_item = models.ForeignKey("market_data.MenuItem", null=True, blank=True, on_delete=models.CASCADE, related_name="ingredient_links")
    owner_item = models.ForeignKey("competitive_analysis.MenuItem", null=True, blank=True, on_delete=models.CASCADE, related_name="ingredient_links")
    ingredient = models.ForeignKey(Ingredient, on_delete=models.PROTECT, related_name="dish_links")
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.SUPPORTING)
    provenance = models.CharField(max_length=12, choices=Provenance.choices)
    evidence = models.TextField(blank=True)
    resolved_by = models.CharField(max_length=8, default="code")  # code (alias matcher) or ai
    extraction_version = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(venue_item__isnull=False, owner_item__isnull=True) | Q(venue_item__isnull=True, owner_item__isnull=False), name="dish_ingredient_one_source"),
            models.UniqueConstraint(fields=["venue_item", "ingredient"], condition=Q(venue_item__isnull=False), name="unique_venue_item_ingredient"),
            models.UniqueConstraint(fields=["owner_item", "ingredient"], condition=Q(owner_item__isnull=False), name="unique_owner_item_ingredient"),
        ]


class DishResolution(models.Model):
    """What the resolver did with one dish item. Matched items with an unchanged hash are never redone."""

    class Status(models.TextChoices):
        MATCHED = "matched", "Matched"
        PARTIAL = "partial", "Partly matched"
        UNRESOLVED = "unresolved", "Unresolved"

    venue = models.ForeignKey("market_data.Venue", on_delete=models.CASCADE, related_name="dish_resolutions")
    venue_item = models.OneToOneField("market_data.MenuItem", null=True, blank=True, on_delete=models.CASCADE, related_name="resolution")
    owner_item = models.OneToOneField("competitive_analysis.MenuItem", null=True, blank=True, on_delete=models.CASCADE, related_name="resolution")
    input_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=12, choices=Status.choices)
    matched_count = models.PositiveIntegerField(default=0)
    unresolved_terms = models.JSONField(default=list, blank=True)
    ai_checked_hash = models.CharField(max_length=64, blank=True)  # input_hash the AI step already handled: never re-sent
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(venue_item__isnull=False, owner_item__isnull=True) | Q(venue_item__isnull=True, owner_item__isnull=False), name="dish_resolution_one_source")]
