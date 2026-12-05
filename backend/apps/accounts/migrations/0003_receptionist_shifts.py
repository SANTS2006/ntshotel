"""Existing hotels: receptionists handle cash, so they need to be able to open a shift."""
from django.db import migrations


def forward(apps, schema_editor):
    for role in apps.get_model("accounts", "Role").objects.filter(code="receptionist", is_system=True):
        if "shifts.manage" not in role.permissions:
            role.permissions = sorted([*role.permissions, "shifts.manage"])
            role.save(update_fields=["permissions"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_alter_user_avatar")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
