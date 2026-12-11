"""Suspending, activating, deleting and restoring a hotel, always with a reason, a record and the sessions cut off."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.accounts.security import revoke_sessions
from apps.audit_logs.service import log_action

from .models import CompanyStatusHistory, Tenant

MESSAGE = {
    "suspended": ("Your hotel has been suspended", "Your hotel's system is unavailable to staff and guests. Please contact the platform."),
    "activated": ("Your hotel is active again", "Your hotel's system is open again for staff and guests."),
    "deleted": ("Your hotel has been removed", "Your hotel has been removed from the platform. Please contact the platform if this is unexpected."),
    "restored": ("Your hotel has been restored", "Your hotel has been restored and is open again."),
    "deactivated": ("Your hotel has been deactivated", "Your hotel's system is unavailable. Please contact the platform."),
}


def announce(tenant, action):
    """Tell the hotel's contact address and its administrators. The reason stays private, so it is not in the message."""
    from apps.notifications.email import platform_branded, send_email
    title, text = MESSAGE[action]
    emails = {tenant.contact_email, *User.objects.filter(tenant=tenant, is_active=True, is_customer=False, branch__isnull=True, role__code="tenant_admin").values_list("email", flat=True)} - {""}
    for to in emails:
        try:
            send_email(to, f"{title} - {tenant.name}", platform_branded(title, f"<p>{text}</p>"))
        except Exception:  # noqa: BLE001 - a mail failure never undoes the change
            pass

S = Tenant.Status
ALLOWED = {  # where each move may start
    S.SUSPENDED: (S.ACTIVE, S.DEACTIVATED),
    S.ACTIVE: (S.SUSPENDED, S.DEACTIVATED),
    S.DEACTIVATED: (S.ACTIVE, S.SUSPENDED),
    S.DELETED: (S.ACTIVE, S.SUSPENDED, S.DEACTIVATED),
}


@transaction.atomic
def purge(tenant, *, user, reason, password, confirm_slug, request=None):
    """Permanently erase a long-deleted hotel's personal details. Needs a super administrator, their own password,
    the hotel's web code typed out, and a reason. Invoices, payments and the audit log are kept: they are the platform's
    and the hotel's financial record. There is no undo."""
    from django.conf import settings
    from datetime import timedelta
    from apps.guestcare import privacy
    from apps.reservations.models import Guest
    from apps.rooms.models import RoomImage
    from .models import HotelPhoto, TenantMonime
    if getattr(user, "platform_role", "") != "super":
        raise ValidationError({"detail": "Only a super administrator can permanently erase a hotel."})
    if not user.check_password(password or ""):
        log_action("tenant.purge_refused", request=request, user=user, tenant=tenant, resource=tenant, new={"why": "wrong password"})
        raise ValidationError({"password": "That is not your password."})
    if (confirm_slug or "").strip() != tenant.slug:
        raise ValidationError({"confirm_slug": "Type the hotel's web code exactly to confirm."})
    if not (reason or "").strip():
        raise ValidationError({"reason": "Say why."})
    wait = int(getattr(settings, "PURGE_AFTER_DAYS", 30))
    if tenant.status != S.DELETED or tenant.purged_at or not tenant.deleted_at or tenant.deleted_at > timezone.now() - timedelta(days=wait):
        raise ValidationError({"detail": f"Only a hotel deleted at least {wait} days ago, and not already erased, can be permanently erased."})
    kept = 0
    for guest in Guest.objects.filter(tenant=tenant, anonymised_at__isnull=True):
        try:
            privacy.anonymise(guest, user=user, request=request, why="hotel erased")
        except Exception:  # noqa: BLE001 - a guest with money still owing is kept, and counted
            kept += 1
    with transaction.atomic():
        for person in User.objects.filter(tenant=tenant):
            revoke_sessions(person)
            if person.avatar:
                person.avatar.delete(save=False)
            person.email = f"erased-{person.pk.hex}@invalid.invalid"
            person.username = User.objects.make_username(person.email, tenant)
            person.full_name, person.phone, person.verified_phone, person.google_sub = "Erased", "", "", ""
            person.notification_prefs, person.mfa_recovery, person.avatar = {}, [], ""
            person.mfa_enabled, person.mfa_secret, person.is_active = False, "", False
            person.set_unusable_password()
            person.save()
        for model in (HotelPhoto, RoomImage):
            for row in model.objects.filter(tenant=tenant):
                try:
                    row.image.delete(save=False)
                except Exception:  # noqa: BLE001
                    pass
                row.delete()
        TenantMonime.objects.filter(tenant=tenant).delete()
        tenant.contact_email = tenant.contact_phone = tenant.whatsapp_number = tenant.address = tenant.status_reason = ""
        tenant.settings, tenant.purged_at = {}, timezone.now()
        tenant.save()
    log_action("tenant.purged", request=request, user=user, tenant=tenant, resource=tenant, new={"reason": reason.strip()[:300], "guests_kept": kept})
    return {"erased": True, "guests_kept_because_money_is_owed": kept}


def change_status(tenant, new, *, reason, user, request=None):
    tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
    reason = (reason or "").strip()
    if new != S.ACTIVE and not reason:
        raise ValidationError({"reason": "Say why."})
    if tenant.status == new:
        raise ValidationError({"detail": f"This hotel is already {new}."})
    if tenant.purged_at:
        raise ValidationError({"detail": "This hotel's details were permanently erased, so it cannot be restored."})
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
    announce(tenant, action)
    return tenant
