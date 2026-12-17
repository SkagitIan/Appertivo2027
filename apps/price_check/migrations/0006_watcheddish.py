from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("price_check", "0005_owner_approved_pairs"),
    ]

    operations = [
        migrations.CreateModel(
            name="WatchedDish",
            fields=[
                (
                    "id",
                    models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID"),
                ),
                ("dish_name", models.CharField(max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "restaurant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="watched_dishes",
                        to="restaurants.restaurant",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "dish_name"],
            },
        ),
        migrations.AddConstraint(
            model_name="watcheddish",
            constraint=models.UniqueConstraint(
                fields=("restaurant", "dish_name"),
                name="price_watch_restaurant_dish",
            ),
        ),
    ]
