"""In-app notifications. Every notification goes through `deliver`, which stores it, pushes it live after commit and
queues any email, SMS or WhatsApp copy its recipient asked for."""
from django.db import transaction
from django.db.models import Q

from apps.accounts.models import User
from apps.notifications import tasks as outbound

from . import realtime
from .models import Notification


def deliver(rows, skip=()):
    created = Notification.objects.bulk_create(rows)
    if created:
        outbound.queue(created, skip=skip)
        transaction.on_commit(lambda: realtime.push(created), robust=True)
    return created


def notify(*, tenant, branch, permission, kind, title, body="", exclude=None):
    """Active staff of this hotel (and branch, or hotel-wide) whose role holds `permission`. `exclude`: the actor."""
    staff = User.objects.filter(Q(branch=branch) | Q(branch__isnull=True), tenant=tenant, is_active=True,
                                is_customer=False, role__isnull=False).select_related("role")
    return deliver([Notification(tenant=tenant, user=u, kind=kind, title=title[:150], body=body[:300])
                    for u in staff if u.has_role_permission(permission) and u.pk != getattr(exclude, "pk", None)])


def notify_user(user, kind, title, body="", *, skip=()):
    """One person (staff or customer). Silently does nothing if there is nobody to tell."""
    if user is None or not user.is_active or user.tenant_id is None:
        return []
    return deliver([Notification(tenant_id=user.tenant_id, user=user, kind=kind, title=title[:150], body=body[:300])],
                   skip=skip)
