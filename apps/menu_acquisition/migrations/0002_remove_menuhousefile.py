from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("menu_acquisition", "0001_initial")]
    operations = [migrations.DeleteModel(name="MenuHouseFile")]
