"""Encrypted logical backups of application data (gzip'd Django JSON fixture, Fernet-encrypted).

Not included: uploaded files (they live in Cloudinary), database credentials, environment secrets, login/refresh
tokens, invitation and verification codes. Fernet works in memory, so this suits modest databases; keep Neon's
point-in-time restore enabled as the primary disaster-recovery tool.
"""
import gzip
import hashlib
import json
import tempfile
from collections import Counter
from datetime import timedelta
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.core.management import call_command
from django.db import connection, transaction
from django.utils import timezone

from apps.audit_logs.service import log_action

from .models import BackupRecord
from .storage import get_storage

EXCLUDED = {"accounts.invitationtoken", "accounts.emailverificationcode", "backups.backuprecord"}


class BackupError(Exception):
    pass


def _cipher():
    if not settings.BACKUP_ENCRYPTION_KEY:
        raise BackupError("BACKUP_ENCRYPTION_KEY is not set; refusing to create unencrypted backups.")
    try:
        return Fernet(settings.BACKUP_ENCRYPTION_KEY.encode())
    except ValueError as exc:
        raise BackupError("BACKUP_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def _models():
    return [m for config in apps.get_app_configs() if config.name.startswith("apps.")
            for m in config.get_models() if m._meta.label_lower not in EXCLUDED]


def _tenant_path(model, seen=()):
    """The lookup that ties a model to a tenant: 'tenant', or 'parent__tenant' for child rows."""
    fields = {f.name: f for f in model._meta.fields}
    if "tenant" in fields:
        return "tenant"
    for f in fields.values():
        if f.is_relation and not f.null and f.related_model not in seen and f.related_model is not model:
            path = _tenant_path(f.related_model, (*seen, model))
            if path:
                return f"{f.name}__{path}"
    return None


def _querysets(tenant):
    for model in _models():
        qs = model._base_manager.all().order_by("pk")
        if tenant is not None:
            if model._meta.label_lower == "tenants.tenant":
                qs = qs.filter(pk=tenant.pk)
            else:
                path = _tenant_path(model)
                if path is None:
                    continue  # platform-wide data (e.g. webhook ids) is not part of a hotel's export
                qs = qs.filter(**{path: tenant})
        yield model, qs


def _export(tenant):
    counts, objects = {}, []
    with transaction.atomic():
        if connection.vendor == "postgresql" and not connection.savepoint_ids:
            with connection.cursor() as cursor:  # one consistent snapshot across all tables
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        for model, qs in _querysets(tenant):
            rows = serializers.serialize("python", qs)
            if rows:
                counts[model._meta.label_lower] = len(rows)
                objects += rows
    from django.core.serializers.json import DjangoJSONEncoder
    return json.dumps(objects, cls=DjangoJSONEncoder).encode(), counts


def run_backup(record):
    try:
        cipher = _cipher()
        payload, counts = _export(record.tenant if record.scope == "tenant" else None)
        blob = cipher.encrypt(gzip.compress(payload))
        scope = f"tenant-{record.tenant.slug}" if record.scope == "tenant" else "platform"
        key = f"backups/{scope}/{timezone.now():%Y%m%dT%H%M%SZ}-{record.pk.hex[:8]}.json.gz.enc"
        get_storage(record.storage).put(key, blob)
        record.key, record.size, record.sha256 = key, len(blob), hashlib.sha256(blob).hexdigest()
        record.record_counts, record.status = counts, BackupRecord.Status.COMPLETED
    except Exception as exc:  # recorded on the row; never include settings or connection strings
        record.status = BackupRecord.Status.FAILED
        record.error = str(exc)[:300] if isinstance(exc, BackupError) else f"{type(exc).__name__} while creating the backup."
    record.completed_at = timezone.now()
    record.save()
    log_action(f"backup.{record.status}", user=record.created_by, tenant=record.tenant, resource=record,
               new={"scope": record.scope, "size": record.size})
    if record.status == "completed":
        verify(record)
    return record


def _decode(blob):
    try:
        return gzip.decompress(_cipher().decrypt(blob))
    except InvalidToken as exc:
        raise BackupError("Cannot decrypt: wrong key, or the file was altered.") from exc


def verify(record):
    """Download again, check the checksum, decrypt, and confirm every record parses with the expected counts."""
    ok = False
    try:
        blob = get_storage(record.storage).get(record.key)
        if hashlib.sha256(blob).hexdigest() == record.sha256:
            objects = json.loads(_decode(blob))
            ok = Counter(o["model"] for o in objects) == Counter(record.record_counts)
    except Exception:
        ok = False
    record.verified_at, record.verified_ok = timezone.now(), ok
    record.save(update_fields=["verified_at", "verified_ok", "updated_at"])
    return ok


def apply_retention(now=None):
    """Delete archives older than BACKUP_RETENTION_DAYS, but never the newest good backup of each scope."""
    cutoff = (now or timezone.now()) - timedelta(days=settings.BACKUP_RETENTION_DAYS)
    keep, purged = set(), 0
    for record in BackupRecord.objects.filter(status="completed").order_by("-created_at"):
        scope = (record.scope, record.tenant_id)
        if record.verified_ok and scope not in keep:
            keep.add(scope)
            continue
        if record.created_at < cutoff:
            get_storage(record.storage).delete(record.key)
            record.status = BackupRecord.Status.PURGED
            record.save(update_fields=["status", "updated_at"])
            purged += 1
    return purged


def restore(blob):
    """Disaster recovery into an EMPTY, migrated database only. It can never overwrite existing data."""
    from apps.accounts.models import User
    from apps.tenants.models import Tenant

    payload = _decode(blob)
    objects = json.loads(payload)
    if not any(o["model"] == "accounts.user" and o["fields"].get("is_platform_admin") for o in objects):
        raise BackupError("This is not a full platform backup. Single-hotel exports cannot be restored automatically.")
    with tempfile.TemporaryDirectory() as folder:
        fixture = Path(folder) / "restore.json"
        fixture.write_bytes(payload)
        with transaction.atomic():
            if Tenant.objects.exists() or User.objects.exists():
                raise BackupError("The database is not empty. Restore only into a new, migrated database.")
            call_command("loaddata", str(fixture), verbosity=0)
            log_action("backup.restored", new={"records": len(objects), "sha256": hashlib.sha256(blob).hexdigest()})
    return len(objects)
