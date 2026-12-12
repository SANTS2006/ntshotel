"""The secret address of the platform admin area.

The Django side owns the whole life of the secret: it makes it (secrets module, 32 letters and digits), keeps only a keyed
hash, checks it on every platform request, expires it, and revokes it at sign-out. Knowing the address is never enough:
the usual sign-in, role check and second step still apply on top.
"""
import hashlib
import hmac
import re
import secrets
import string
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from rest_framework import exceptions
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import PlatformAccessSecret

HEADER = "X-Platform-Access"
ALPHABET = string.ascii_letters + string.digits
LENGTH = 32
SHAPE = re.compile(r"^[A-Za-z0-9]{32}$")
MAX_PENDING = 50  # unclaimed secrets alive at once; stops the table being flooded


def _digest(raw):
    return hmac.new(settings.SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()


def _who(request):
    from apps.audit_logs.service import client_ip
    return hashlib.sha256(f"{settings.SECRET_KEY}:{client_ip(request)}".encode()).hexdigest()[:64]


def issue(request):
    """A new secret. Returns the plain text once; the database holds only its hash. Independent of any other secret,
    so asking for one can never lock out an administrator who is already signed in."""
    now = timezone.now()
    PlatformAccessSecret.objects.filter(revoked_at__isnull=True, expires_at__lt=now).update(revoked_at=now, revoked_reason="expired")
    if PlatformAccessSecret.objects.filter(revoked_at__isnull=True, claimed_at__isnull=True, expires_at__gte=now).count() >= MAX_PENDING:
        return None
    ttl = timedelta(minutes=settings.PLATFORM_ACCESS_LOGIN_MINUTES)
    from django.db import IntegrityError, transaction
    for _ in range(5):
        raw = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
        try:  # the unique hash makes two simultaneous requests harmless; a clash (astronomically rare) just draws again
            with transaction.atomic():
                PlatformAccessSecret.objects.create(digest=_digest(raw), expires_at=now + ttl, requested_from=_who(request))
            return raw
        except IntegrityError:
            continue
    return None


def find(raw):
    """The live record for this secret, or None. Expired and revoked secrets are never returned."""
    if not raw or not SHAPE.match(raw):
        return None
    row = PlatformAccessSecret.objects.filter(digest=_digest(raw), revoked_at__isnull=True, expires_at__gte=timezone.now()).first()
    return row


def raw_from(request):
    return request.headers.get(HEADER, "")


def valid(request):
    return find(raw_from(request)) is not None


def claim(request, user):
    """Signed in through this secret: from now it lasts as long as a platform session, and is tied to this person."""
    row = find(raw_from(request))
    if row is None:
        return False
    row.claimed_by, row.claimed_at = user, timezone.now()
    row.expires_at = row.claimed_at + timedelta(minutes=settings.PLATFORM_ACCESS_SESSION_MINUTES)
    row.save(update_fields=["claimed_by", "claimed_at", "expires_at"])
    return True


def revoke(request=None, user=None, reason="logout"):
    """Sign-out: this secret, and any other still held by this person, stop working at once."""
    now = timezone.now()
    live = PlatformAccessSecret.objects.filter(revoked_at__isnull=True)
    raw = raw_from(request) if request is not None else ""
    from django.db.models import Q
    match = Q(pk__in=[])
    if raw and SHAPE.match(raw):
        match |= Q(digest=_digest(raw))
    if user is not None:
        match |= Q(claimed_by=user)
    return live.filter(match).update(revoked_at=now, revoked_reason=reason)


def too_many_misses(request):
    """Counts guesses at the address; past the limit the caller only ever sees the same 404."""
    key = f"platform-miss:{_who(request)}"
    return cache.get(key, 0) >= settings.PLATFORM_ACCESS_MAX_MISSES


def note_miss(request):
    key = f"platform-miss:{_who(request)}"
    cache.set(key, cache.get(key, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)


class PlatformAwareJWT(JWTAuthentication):
    """Platform accounts are honoured only with a live secret. Without one the request meets a plain 404, whatever token it
    carries, so the platform area has no other way in. Hotel accounts are untouched."""

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, _ = result
        if getattr(user, "is_platform_admin", False) and not valid(request):
            note_miss(request)
            raise exceptions.NotFound()
        return result
