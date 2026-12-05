from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.backups import services
from apps.backups.storage import get_storage


class Command(BaseCommand):
    help = "Restore a full platform backup into an EMPTY, migrated database."

    def add_arguments(self, parser):
        parser.add_argument("source", help="Path to a downloaded archive, or its storage key with --storage.")
        parser.add_argument("--storage", choices=["r2", "local"], help="Fetch `source` from this storage.")
        parser.add_argument("--confirm", default="", help="Must be exactly RESTORE.")

    def handle(self, source, storage, confirm, **options):
        if confirm != "RESTORE":
            raise CommandError("Nothing was changed. Re-run with --confirm RESTORE to proceed.")
        try:
            blob = get_storage(storage).get(source) if storage else Path(source).read_bytes()
            count = services.restore(blob)
        except (services.BackupError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Restored {count} records."))
