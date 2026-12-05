"""Existing hotels: only the owner's role may take money out of the hotel's payment account."""
from django.db import migrations


def forward(apps, schema_editor):
    for role in apps.get_model("accounts", "Role").objects.filter(code="tenant_admin", is_system=True):
        if "payments.withdraw" not in role.permissions:
            role.permissions = sorted([*role.permissions, "payments.withdraw"])
            role.save(update_fields=["permissions"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_user_notification_prefs_user_verified_phone")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
