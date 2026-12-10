"""Suspending, activating, deleting and restoring a hotel, always with a reason, a record and the sessions cut off."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.accounts.security import revoke_sessions
from apps.audit_logs.service import log_action

from .models import CompanyStatusHistory, Tenant

S = Tenant.Status
ALLOWED = {  # where each move may start
    S.SUSPENDED: (S.ACTIVE, S.DEACTIVATED),
    S.ACTIVE: (S.SUSPENDED, S.DEACTIVATED),
    S.DEACTIVATED: (S.ACTIVE, S.SUSPENDED),
    S.DELETED: (S.ACTIVE, S.SUSPENDED, S.DEACTIVATED),
}


@transaction.atomic
def change_status(tenant, new, *, reason, user, request=None):
    tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
    reason = (reason or "").strip()
    if new != S.ACTIVE and not reason:
        raise ValidationError({"reason": "Say why."})
    if tenant.status == new:
        raise ValidationError({"detail": f"This hotel is already {new}."})
    if tenant.status == S.DELETED and new != S.ACTIVE:
        raise ValidationError({"detail": "A deleted hotel can only be restored."})
    if new == S.ACTIVE and tenant.status not in (S.SUSPENDED, S.DEACTIVATED, S.DELETED):
        raise ValidationError({"detail": "This hotel is already active."})
    old = tenant.status
    tenant.status, tenant.status_reason, tenant.status_changed_at = new, reason[:300], timezone.now()
    tenant.deleted_at = timezone.now() if new == S.DELETED else None
    tenant.save(update_fields=["status", "status_reason", "status_changed_at", "deleted_at", "updated_at"])
    CompanyStatusHistory.objects.create(tenant=tenant, from_status=old, to_status=new, reason=reason[:300] or "Reactivated", by=user)
    if new != S.ACTIVE:  # nobody stays signed in to a hotel that is closed
        for person in User.objects.filter(tenant=tenant):
            revoke_sessions(person)
    action = {S.ACTIVE: "restored" if old == S.DELETED else "activated", S.SUSPENDED: "suspended", S.DELETED: "deleted", S.DEACTIVATED: "deactivated"}[new]
    log_action(f"tenant.{action}", request=request, user=user, tenant=tenant, resource=tenant, previous={"status": old}, new={"status": new, "reason": reason[:300]})
    return tenant
