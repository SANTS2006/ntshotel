"""A hotel's own Monime space: store its credentials encrypted, rotate them, check them. Secrets never leave this module
in clear text except to sign or authorise a request to Monime itself."""
from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit_logs.service import log_action

from .models import TenantMonime


def _fernet():
    from cryptography.fernet import Fernet
    key = getattr(settings, "MONIME_CREDENTIALS_KEY", "")
    if not key:
        raise ValidationError({"detail": "Set MONIME_CREDENTIALS_KEY (a Fernet key) in the environment before saving hotel credentials."})
    return Fernet(key.encode())


def creds_for(tenant):
    """(space_id, access_token, webhook_secret) for a hotel with its own space, else None (the shared account is used)."""
    row = TenantMonime.objects.filter(tenant=tenant).first() if tenant is not None else None
    if not row:
        return None
    f = _fernet()
    return row.space_id, f.decrypt(row.token_encrypted.encode()).decode(), f.decrypt(row.webhook_secret_encrypted.encode()).decode()


def save(tenant, *, space_id, token, webhook_secret, user, request=None):
    """Set or rotate. The previous values are overwritten and cannot be read back."""
    f = _fernet()
    row = TenantMonime.objects.filter(tenant=tenant).first()
    values = {"space_id": space_id.strip(), "token_encrypted": f.encrypt(token.encode()).decode(),
              "webhook_secret_encrypted": f.encrypt(webhook_secret.encode()).decode(), "status": "unchecked", "checked_at": None, "updated_by": user}
    if row:
        for k, v in values.items():
            setattr(row, k, v)
        row.rotated_at = timezone.now()
        row.save()
    else:
        row = TenantMonime.objects.create(tenant=tenant, **values)
    log_action("tenant.monime_credentials_rotated" if row.rotated_at else "tenant.monime_credentials_set", request=request, user=user,
               tenant=tenant, resource=tenant, new={"space_id": row.space_id})  # never the token or secret
    return row


def remove(tenant, *, user, request=None):
    TenantMonime.objects.filter(tenant=tenant).delete()
    log_action("tenant.monime_credentials_removed", request=request, user=user, tenant=tenant, resource=tenant)


def check(tenant, *, user, request=None):
    """Ask Monime, with this hotel's own credentials, whether they are accepted."""
    from apps.payments import monime
    row = TenantMonime.objects.get(tenant=tenant)
    try:
        monime.ping(tenant=tenant)
        row.status = "valid"
    except monime.MonimeError as exc:
        if not exc.definite:  # Monime could not be reached or gave no clear answer: that says nothing about the credentials
            raise ValidationError({"detail": "Could not reach Monime to check these credentials. Try again shortly."})
        row.status = "invalid"
    row.checked_at = timezone.now()
    row.save(update_fields=["status", "checked_at", "updated_at"])
    if row.status == "invalid":
        from .billing import _tell
        _tell(tenant, "Your Monime connection needs attention", "<p>The platform could not use your Monime credentials. Online payments may fail until they are updated.</p>")
    log_action("tenant.monime_credentials_checked", request=request, user=user, tenant=tenant, resource=tenant, new={"status": row.status})
    return row


def summary(tenant, request=None):
    row = TenantMonime.objects.filter(tenant=tenant).first()
    base = (getattr(settings, "BACKEND_URL", "") or "").rstrip("/")
    return {"own_space": bool(row), "space_id": row.space_id if row else "", "status": row.status if row else "shared", "checked_at": row.checked_at if row else None,
            "rotated_at": row.rotated_at if row else None, "webhook_url": f"{base}/api/v1/webhooks/monime/{tenant.slug}/"}
