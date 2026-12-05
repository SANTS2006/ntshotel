SENSITIVE_KEYS = {"password", "new_password", "old_password", "token", "access", "refresh", "secret", "api_key", "code", "temp_password", "otp", "new_secret", "recovery_codes"}


def redact(data):
    if isinstance(data, dict):
        return {k: ("***" if k.lower() in SENSITIVE_KEYS else redact(v)) for k, v in data.items()}
    if isinstance(data, list):
        return [redact(v) for v in data]
    return data


def client_ip(request):
    if request is None:
        return None
    # Behind a trusted load balancer the first hop of X-Forwarded-For is the client.
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    return (xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR")) or None


def log_action(action, *, request=None, user=None, tenant=None, branch=None, resource=None, previous=None, new=None):
    from .models import AuditLog
    user = user or (getattr(request, "user", None) if request is not None else None)
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    return AuditLog.objects.create(
        tenant=tenant or getattr(user, "tenant", None), branch=branch or getattr(user, "branch", None), user=user,
        action=action,
        resource_type=type(resource).__name__ if resource is not None else "",
        resource_id=str(getattr(resource, "pk", "")) if resource is not None else "",
        ip_address=client_ip(request),
        user_agent=(request.META.get("HTTP_USER_AGENT", "")[:255] if request is not None else ""),
        previous_values=redact(previous) if previous is not None else None,
        new_values=redact(new) if new is not None else None,
    )
