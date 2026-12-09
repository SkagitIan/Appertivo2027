from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("delivery_menu", "0001_initial"), ("competitive_analysis", "0007_menuitem_original_name_text")]
    operations = [
        migrations.RemoveField(model_name="menuanalysis", name="menu_file"),
        migrations.AddField(model_name="menuanalysis", name="menu", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="delivery_analyses", to="competitive_analysis.menu")),
        migrations.AddField(model_name="itemrecommendation", name="menu_item", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="delivery_recommendations", to="competitive_analysis.menuitem")),
    ]
