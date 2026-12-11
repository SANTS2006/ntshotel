from django.core.management.base import BaseCommand

from apps.rooms.models import RoomImage
from apps.tenants.models import HotelPhoto


class Command(BaseCommand):
    help = "Record the size of pictures uploaded before storage limits existed, so they count against the plan."

    def handle(self, *args, **options):
        done = failed = 0
        for model in (HotelPhoto, RoomImage):
            for row in model.objects.filter(size_bytes=0).exclude(image=""):
                try:
                    size = row.image.size
                except Exception:  # noqa: BLE001 - file missing or storage unreachable: leave it at 0
                    failed += 1
                    continue
                model.objects.filter(pk=row.pk).update(size_bytes=size)
                done += 1
        self.stdout.write(f"Updated {done} pictures; {failed} could not be read.")
