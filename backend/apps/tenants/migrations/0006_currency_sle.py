import django.core.validators
from django.db import migrations, models

import apps.tenants.models


def to_sle(apps, schema_editor):
    """Every company starts on SLE. Records already made keep the currency they were made in."""
    apps.get_model("tenants", "Tenant").objects.exclude(currency="SLE").update(currency="SLE")


class Migration(migrations.Migration):
    dependencies = [("tenants", "0005_site_messages")]
    operations = [
        migrations.AlterField(model_name="tenant", name="currency", field=models.CharField(
            default="SLE", max_length=3, validators=[apps.tenants.models.validate_currency])),
        migrations.RunPython(to_sle, migrations.RunPython.noop),
    ]
