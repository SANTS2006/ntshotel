"""PostgreSQL-only: make double booking impossible at the database level.
No-op on other engines (SQLite is for local logic tests only; there the service-layer locks apply)."""
from django.db import migrations

TABLE = "reservations_reservationroom"

FORWARD = [
    "CREATE EXTENSION IF NOT EXISTS btree_gist",
    # Whole-room allocations: no two active rows for one room may overlap (check_out day is free for the next guest).
    f"""ALTER TABLE {TABLE} ADD CONSTRAINT no_overlap_room EXCLUDE USING gist
        (room_id WITH =, daterange(check_in, check_out, '[)') WITH &&) WHERE (is_active AND bed_id IS NULL)""",
    # Bed-level allocations (hostels).
    f"""ALTER TABLE {TABLE} ADD CONSTRAINT no_overlap_bed EXCLUDE USING gist
        (bed_id WITH =, daterange(check_in, check_out, '[)') WITH &&) WHERE (is_active AND bed_id IS NOT NULL)""",
]
BACKWARD = [f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS no_overlap_bed",
            f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS no_overlap_room"]


def _run(statements):
    def fn(apps, schema_editor):
        if schema_editor.connection.vendor != "postgresql":
            return
        for sql in statements:
            schema_editor.execute(sql)
    return fn


class Migration(migrations.Migration):
    dependencies = [("reservations", "0001_initial")]
    operations = [migrations.RunPython(_run(FORWARD), _run(BACKWARD))]
