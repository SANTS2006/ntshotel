from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.backups import services
from apps.backups.hotel import restore_hotel
from apps.backups.storage import get_storage


class Command(BaseCommand):
    help = ("Bring back one hotel's missing records from a platform or hotel backup. Previews unless --confirm RESTORE. "
            "Never updates or deletes anything.")

    def add_arguments(self, parser):
        parser.add_argument("hotel", help="The hotel's slug.")
        parser.add_argument("source", help="Path to a downloaded archive, or its storage key with --storage.")
        parser.add_argument("--storage", choices=["r2", "local"], help="Fetch `source` from this storage.")
        parser.add_argument("--confirm", default="", help="RESTORE to apply; without it nothing changes.")

    def handle(self, hotel, source, storage, confirm, **options):
        apply = confirm == "RESTORE"
        if confirm and not apply:
            raise CommandError("Nothing was changed. --confirm must be exactly RESTORE.")
        try:
            blob = get_storage(storage).get(source) if storage else Path(source).read_bytes()
            report = restore_hotel(blob, hotel, apply=apply)
        except (services.BackupError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        for label, counts in sorted(report.items()):
            self.stdout.write(f"  {label}: {counts['missing']} missing, {counts['different']} changed since the backup")
        missing = sum(c["missing"] for c in report.values())
        if not missing:
            self.stdout.write("No records are missing. Changed records are never overwritten.")
        elif apply:
            self.stdout.write(self.style.SUCCESS(f"Restored {missing} records. Changed records were left as they are."))
        else:
            self.stdout.write(f"Preview only: {missing} records would be restored. Re-run with --confirm RESTORE.")
