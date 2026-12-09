from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [("restaurants", "0001_initial"), ("menu_acquisition", "0001_initial")]
    operations = [
        migrations.CreateModel(name="MenuAnalysis", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("status", models.CharField(choices=[("complete", "Complete"), ("failed", "Failed")], default="complete", max_length=20)),
            ("assumptions", models.JSONField(blank=True, default=dict)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("menu_file", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="delivery_analyses", to="menu_acquisition.menuhousefile")),
            ("restaurant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="delivery_menu_analyses", to="restaurants.restaurant")),
        ], options={"ordering": ["-created_at"]}),
        migrations.CreateModel(name="ItemRecommendation", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("item_index", models.PositiveIntegerField()), ("name", models.CharField(max_length=300)), ("category", models.CharField(blank=True, max_length=120)), ("description", models.TextField(blank=True)), ("price", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)), ("decision", models.CharField(choices=[("keep", "Keep"), ("bundle", "Bundle"), ("fix", "Fix"), ("remove", "Remove")], max_length=20)), ("score", models.IntegerField(default=0)), ("estimated_contribution", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)), ("reason", models.CharField(max_length=500)), ("included", models.BooleanField(default=True)), ("proposed_price", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)), ("analysis", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="recommendations", to="delivery_menu.menuanalysis")),
        ]),
        migrations.CreateModel(name="DeliveryMenuPlan", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("approved_at", models.DateTimeField(auto_now_add=True)), ("analysis", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="plans", to="delivery_menu.menuanalysis")), ("restaurant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="delivery_menu_plans", to="restaurants.restaurant"))]),
        migrations.CreateModel(name="DeliveryMenuPlanItem", fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("included", models.BooleanField(default=True)), ("final_price", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)), ("position", models.PositiveIntegerField(default=0)), ("bundle_note", models.CharField(blank=True, max_length=300)), ("plan", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="items", to="delivery_menu.deliverymenuplan")), ("recommendation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="delivery_menu.itemrecommendation"))]),
    ]

