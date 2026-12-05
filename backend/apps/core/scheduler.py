"""The scheduled jobs, run inside the web process where there is no Celery worker or scheduler (free hosting).

They run only while the web process is awake. Bookings stay correct regardless: a lapsed hold is ignored when
availability is checked. Run exactly one web process when this is on.
"""
import logging
import threading
import time
from datetime import timedelta
from importlib import import_module

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

logger = logging.getLogger(__name__)
TICK = 60
SOONEST = 300  # no job more often than this: each run wakes a database that otherwise sleeps
_started = threading.Event()


def due(last, now, every):
    return last is None or now - last >= max(every, SOONEST)


def _backup_needed():
    """Once a day however often the process restarts, and only where backups are set up."""
    from apps.backups.models import BackupRecord

    if not settings.BACKUP_ENCRYPTION_KEY or (settings.BACKUP_STORAGE == "r2" and not settings.R2_BUCKET):
        return False
    return not BackupRecord.objects.filter(scope="platform", created_at__gte=timezone.now() - timedelta(hours=23)).exists()


def run_due(last, now):
    """Run whatever is due. `last` maps job name to when it last ran, and is updated."""
    for name, entry in settings.CELERY_BEAT_SCHEDULE.items():
        backup = name == "nightly-backup"
        every = SOONEST * 12 if backup else entry["schedule"]  # look hourly; the check below decides
        if not due(last.get(name), now, every):
            continue
        last[name] = now
        try:
            close_old_connections()
            if backup and not _backup_needed():
                continue
            module, function = entry["task"].rsplit(".", 1)
            getattr(import_module(module), function)()
        except Exception:  # one failing job must not stop the others
            logger.exception("Scheduled job %s failed", name)
        finally:
            close_old_connections()


def _loop():
    last = {}
    while True:
        time.sleep(TICK)
        run_due(last, time.monotonic())


def start():
    if not _started.is_set():
        _started.set()
        threading.Thread(target=_loop, name="scheduler", daemon=True).start()
        logger.info("Running scheduled jobs inside the web process.")
