"""Bring back one hotel's lost records from a backup, leaving everything that still exists exactly as it is.

It inserts records that are in the backup and no longer in the database. It never updates or deletes, so it cannot undo
an edit, and it never touches another hotel. A preview does the whole restore and then rolls it back, so conflicts show
before anything changes. Server command only: there is deliberately no API for this.
"""
import hashlib
import json

from django.apps import apps
from django.core import serializers
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, connection, models, transaction

from apps.audit_logs.service import log_action

from .services import BackupError, _decode, _models, _tenant_path

# credentials that were spent or withdrawn must stay that way
NEVER = {"accounts.passwordresettoken"}
# numbered by the database, so a number says nothing about which hotel's row it is: rebuilt instead of copied
COUNTERS = "payments.invoicecounter"
IGNORE_WHEN_COMPARING = {"updated_at", "last_login"}


class _Preview(Exception):
    pass


def _of_hotel(objects, slug):
    """The backup's records that belong to the hotel, following child rows up to their parent."""
    tenants = [o for o in objects if o["model"] == "tenants.tenant" and o["fields"].get("slug") == slug]
    if not tenants:
        raise BackupError(f"There is no hotel '{slug}' in this backup.")
    tenant_pk = str(tenants[0]["pk"])
    index = {(o["model"], str(o["pk"])): o for o in objects}
    paths = {m._meta.label_lower: _tenant_path(m) for m in _models()}

    def owner(obj):
        label = obj["model"]
        if label == "tenants.tenant":
            return str(obj["pk"])
        path = paths.get(label)
        if path is None:
            return None
        first = path.split("__")[0]
        value = obj["fields"].get(first)
        if path == "tenant":
            return None if value is None else str(value)
        parent = apps.get_model(label)._meta.get_field(first).related_model._meta.label_lower
        parent_obj = index.get((parent, str(value)))
        return owner(parent_obj) if parent_obj else None

    return tenant_pk, [o for o in objects if o["model"] not in NEVER and owner(o) == tenant_pk]


def _comparable(fields):
    return {k: sorted(map(str, v)) if isinstance(v, list) else v
            for k, v in fields.items() if k not in IGNORE_WHEN_COMPARING}


def _live(model, pks, tenant_pk):
    """{pk: serialized row} for those that exist. Stops if any belongs to somebody else."""
    path = None if model._meta.label_lower == "tenants.tenant" else _tenant_path(model)
    found = {}
    for start in range(0, len(pks), 500):
        chunk = pks[start:start + 500]
        rows = list(model._base_manager.filter(pk__in=chunk))
        if path and rows:
            own = model._base_manager.filter(pk__in=chunk, **{path: tenant_pk}).count()
            if own != len(rows):
                raise BackupError(f"A {model._meta.verbose_name} in the backup now belongs to another hotel. "
                                  "Nothing was changed.")
        for row in json.loads(json.dumps(serializers.serialize("python", rows), cls=DjangoJSONEncoder)):
            found[str(row["pk"])] = row["fields"]
    return found


def _counters(tenant_pk, saved):
    """A number that was ever issued must not be issued again."""
    Counter = apps.get_model("payments", "InvoiceCounter")
    Invoice = apps.get_model("payments", "Invoice")
    highest = {o["fields"]["kind"]: o["fields"]["last"] for o in saved}
    for kind, sequence in Invoice._base_manager.filter(tenant_id=tenant_pk).values_list("kind", "sequence"):
        highest[kind] = max(highest.get(kind, 0), sequence)
    for kind, number in highest.items():
        counter, _ = Counter._base_manager.get_or_create(tenant_id=tenant_pk, kind=kind)
        if counter.last < number:
            counter.last = number
            counter.save(update_fields=["last"])


def _insert(deserialized):
    models.Model.save_base(deserialized.object, raw=True, force_insert=True)  # raw keeps the saved timestamps
    for name, values in deserialized.m2m_data.items():
        getattr(deserialized.object, name).set(values)


def restore_hotel(blob, slug, *, apply=False):
    """Returns {model label: {"missing": n, "different": n}}. Changes nothing unless `apply`."""
    objects = json.loads(_decode(blob))
    tenant_pk, mine = _of_hotel(objects, slug)
    Tenant = apps.get_model("tenants", "Tenant")
    if Tenant.objects.filter(slug=slug).exclude(pk=tenant_pk).exists():
        raise BackupError(f"'{slug}' now belongs to a different hotel. Nothing was changed.")

    by_model = {}
    for obj in mine:
        by_model.setdefault(obj["model"], []).append(obj)
    report = {}
    try:
        with transaction.atomic():
            Tenant.objects.select_for_update().filter(pk=tenant_pk).first()
            missing, existing = [], []
            for label, rows in by_model.items():
                if label == COUNTERS:
                    continue
                live = _live(apps.get_model(label), [str(o["pk"]) for o in rows], tenant_pk)
                gone = [o for o in rows if str(o["pk"]) not in live]
                different = 0
                for o in rows:
                    now = live.get(str(o["pk"]))
                    if now is None:
                        continue
                    existing.append(o)
                    saved = _comparable(o["fields"])
                    if any(_comparable(now).get(k) != v for k, v in saved.items() if k in now):
                        different += 1
                missing += gone
                if gone or different:
                    report[label] = {"missing": len(gone), "different": different}
            current = None
            try:
                for item in serializers.deserialize("python", missing, ignorenonexistent=True):
                    current = item.object
                    _insert(item)
                _relink(existing, missing)
                _counters(tenant_pk, by_model.get(COUNTERS, []))
                current = None
                connection.check_constraints()
            except IntegrityError as exc:
                what = f" a {current._meta.verbose_name} ({current.pk})" if current is not None else " the records"
                raise BackupError(f"Could not restore{what}: it clashes with something created since the backup, or "
                                  f"refers to a record that is not in it. Nothing was changed.") from exc
            if not apply:
                raise _Preview
            log_action("backup.hotel_restored", tenant=Tenant.objects.get(pk=tenant_pk),
                       new={"records": len(missing), "sha256": hashlib.sha256(blob).hexdigest(),
                            "restored": {k: v["missing"] for k, v in report.items() if v["missing"]}})
    except _Preview:
        pass
    return report


def _relink(existing, restored):
    """Put back many-to-many links from surviving records to restored ones. Other links are left alone."""
    brought_back = {(o["model"], str(o["pk"])) for o in restored}
    for obj in existing:
        model = apps.get_model(obj["model"])
        for field in model._meta.many_to_many:
            target = field.related_model._meta.label_lower
            links = [v for v in obj["fields"].get(field.name, []) if (target, str(v)) in brought_back]
            if links:
                getattr(model._base_manager.get(pk=obj["pk"]), field.name).add(*links)
