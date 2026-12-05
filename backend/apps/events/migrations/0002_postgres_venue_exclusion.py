"""PostgreSQL-only guard against double-booking a venue."""
from django.db import migrations

FORWARD = [
    "CREATE EXTENSION IF NOT EXISTS btree_gist",
    """ALTER TABLE events_eventbooking ADD CONSTRAINT no_overlap_venue EXCLUDE USING gist
       (venue_id WITH =, daterange(start_date, end_date, '[]') WITH &&) WHERE (status IN ('tentative', 'confirmed'))""",
]
BACKWARD = ["ALTER TABLE events_eventbooking DROP CONSTRAINT IF EXISTS no_overlap_venue"]


def _run(statements):
    def fn(apps, schema_editor):
        if schema_editor.connection.vendor == "postgresql":
            for sql in statements:
                schema_editor.execute(sql)
    return fn


class Migration(migrations.Migration):
    dependencies = [("events", "0001_initial")]
    operations = [migrations.RunPython(_run(FORWARD), _run(BACKWARD))]
