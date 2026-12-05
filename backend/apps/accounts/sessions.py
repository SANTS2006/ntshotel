"""Refresh-token rotation that survives a lost reply.

Rotation spends the old token. If the browser never receives the new one (the page was reloaded or the connection
dropped mid-request) it comes back with the spent token. For a few seconds that is accepted again, but only while the
token that replaced it is still unused and not revoked, so sign-out, password changes and ordinary reuse stay refused.
"""
from django.conf import settings
from django.core.cache import cache
from rest_framework_simplejwt.exceptions import TokenBackendError, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import get_md5_hash_password

from .models import User


def _key(jti):
    return f"refresh-replaced:{jti}"


def _spent(jti):
    return BlacklistedToken.objects.filter(token__jti=jti).exists()


def _exchange(token):
    ser = TokenRefreshSerializer(data={"refresh": token})
    try:
        ser.is_valid(raise_exception=True)
    except TokenError:
        raise
    except Exception as exc:
        raise TokenError(str(exc)) from exc
    return ser.validated_data["access"], ser.validated_data["refresh"]


def _remember(old, new):
    if settings.REFRESH_REUSE_SECONDS > 0:
        jti = RefreshToken(old, verify=False)["jti"]
        cache.set(_key(jti), RefreshToken(new, verify=False)["jti"], settings.REFRESH_REUSE_SECONDS)


def _replace_lost(token):
    """A fresh pair for a token whose replacement never arrived, or TokenError."""
    old = RefreshToken(token, verify=False)
    try:
        old.token_backend.decode(token, verify=True)  # signature and expiry
    except TokenBackendError as exc:
        raise TokenError(str(exc)) from exc
    successor = cache.get(_key(old["jti"]))
    if not successor or _spent(successor):
        raise TokenError("Token is blacklisted")
    user = User.objects.filter(pk=old["user_id"], is_active=True).first()
    if user is None or old.get("hash_password") != get_md5_hash_password(user.password):
        raise TokenError("Session ended")
    cache.delete(_key(old["jti"]))  # once only
    # retire the lost token so at most one session continues
    from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
    lost = OutstandingToken.objects.filter(jti=successor).first()
    if lost:
        BlacklistedToken.objects.get_or_create(token=lost)
    fresh = RefreshToken.for_user(user)
    fresh["tenant"] = str(user.tenant_id) if user.tenant_id else None
    return str(fresh.access_token), str(fresh)


def rotate(token):
    """(access, refresh) for a refresh token."""
    try:
        access, new = _exchange(token)
    except TokenError:
        return _replace_lost(token)  # deliberately not remembered: the grace works once
    _remember(token, new)
    return access, new
