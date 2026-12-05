from celery import shared_task
from django.conf import settings

from . import services
from .models import BackupRecord


@shared_task
def run_backup_task(record_id):
    services.run_backup(BackupRecord.objects.get(pk=record_id))


@shared_task
def nightly_backup():
    record = BackupRecord.objects.create(scope="platform", storage=settings.BACKUP_STORAGE)
    services.run_backup(record)
    services.apply_retention()
