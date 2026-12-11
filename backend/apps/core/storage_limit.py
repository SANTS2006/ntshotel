"""Every picture a hotel uploads (logo, avatars, menu, services, maintenance, lost-and-found) counts against its plan's storage.
Room and website pictures keep their size on the row itself."""
from django.apps import apps
from django.db.models import ImageField
from django.db.models.signals import post_delete, post_save, pre_save

SELF_COUNTED = {"rooms.roomimage", "tenants.hotelphoto"}


def _tenant(instance):
    from apps.tenants.models import Tenant
    return instance if isinstance(instance, Tenant) else getattr(instance, "tenant", None)


def _fields(instance):
    return [f for f in instance._meta.get_fields() if isinstance(f, ImageField)]


def _key(instance, field):
    return f"{instance._meta.label_lower}.{instance.pk}.{field.name}"[:160]


def before_save(sender, instance, **kw):
    tenant = _tenant(instance)
    if not tenant:
        return
    from apps.tenants.billing import check_storage
    for f in _fields(instance):
        file = getattr(instance, f.name)
        if file and not getattr(file, "_committed", True):
            check_storage(tenant, getattr(file, "size", 0) or 0)


def after_save(sender, instance, **kw):
    tenant = _tenant(instance)
    if not tenant:
        return
    from apps.tenants.models import StoredFile
    for f in _fields(instance):
        file = getattr(instance, f.name)
        if file:
            try:
                size = file.size
            except Exception:  # noqa: BLE001 - unreadable file: counted as nothing rather than blocking the save
                continue
            StoredFile.objects.update_or_create(key=_key(instance, f), defaults={"tenant": tenant, "size_bytes": size})
        else:
            StoredFile.objects.filter(key=_key(instance, f)).delete()


def after_delete(sender, instance, **kw):
    from apps.tenants.models import StoredFile
    for f in _fields(instance):
        StoredFile.objects.filter(key=_key(instance, f)).delete()


def install():
    for model in apps.get_models():
        label = model._meta.label_lower
        if label in SELF_COUNTED or label == "tenants.storedfile" or not _fields_of(model):
            continue
        pre_save.connect(before_save, sender=model, weak=False)
        post_save.connect(after_save, sender=model, weak=False)
        post_delete.connect(after_delete, sender=model, weak=False)


def _fields_of(model):
    return [f for f in model._meta.get_fields() if isinstance(f, ImageField)]
