from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("competitive_analysis", "0006_analysisrun_demandsignal_metric_finding_productmatch_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="menuitem",
            name="original_name",
            field=models.TextField(),
        ),
    ]
