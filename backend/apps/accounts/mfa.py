"""Two-step sign-in with an authenticator app (TOTP, RFC 6238) and single-use recovery codes.

The shared secret is stored encrypted with MFA_ENCRYPTION_KEY (falls back to DJANGO_SECRET_KEY): changing that key
makes existing authenticators stop working until two-step sign-in is reset for those accounts.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from reportlab.graphics import renderSVG
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing

from .models import User

STEP = 30
RECOVERY_CODES = 8
ISSUER = "NTS Hospitality Hub"


class TooManyAttempts(Exception):
    pass


def _cipher():
    key = settings.MFA_ENCRYPTION_KEY or settings.SECRET_KEY
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"mfa:{key}".encode()).digest()))


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def encrypt(secret):
    return _cipher().encrypt(secret.encode()).decode()


def decrypt(stored):
    try:
        return _cipher().decrypt(stored.encode()).decode()
    except InvalidToken:
        return None


def code_at(secret, step):
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def matching_step(secret, code, last_step=0, now=None):
    """The time step this code belongs to (one step of clock drift allowed), never one already used."""
    current = int(now if now is not None else time.time()) // STEP
    for step in (current - 1, current, current + 1):
        if step > last_step and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def provisioning_uri(secret, user):
    account = f"{user.email} ({user.tenant.slug})" if user.tenant_id else user.email
    query = urlencode({"secret": secret, "issuer": ISSUER})
    return f"otpauth://totp/{quote(ISSUER)}:{quote(account)}?{query}"


def qr_svg(text):
    widget = QrCodeWidget(text)
    x0, y0, x1, y1 = widget.getBounds()
    size = 220
    drawing = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
    drawing.add(widget)
    return renderSVG.drawToString(drawing)


def _hash_recovery(user, code):
    return hashlib.sha256(f"{user.pk}:{code}".encode()).hexdigest()


def new_recovery_codes(user):
    """Returns the codes to show once, and the hashes to store."""
    codes = [f"{secrets.token_hex(4)}-{secrets.token_hex(4)}" for _ in range(RECOVERY_CODES)]
    return codes, [_hash_recovery(user, c) for c in codes]


def consume(user, code):
    """Accept an authenticator code or a recovery code, once. Wrong codes lock the account's second step for a while."""
    key = f"mfa-fail:{user.pk}"
    if cache.get(key, 0) >= settings.LOGIN_MAX_ATTEMPTS:
        raise TooManyAttempts
    code = str(code).strip().lower().replace(" ", "")
    with transaction.atomic():
        row = User.objects.select_for_update().get(pk=user.pk)
        secret = decrypt(row.mfa_secret) if row.mfa_secret else None
        step = matching_step(secret, code, row.mfa_last_step) if secret and len(code) == 6 else None
        if step is not None:
            row.mfa_last_step = step
            row.save(update_fields=["mfa_last_step"])
        else:
            hashed = _hash_recovery(row, code)
            if hashed not in row.mfa_recovery:
                cache.set(key, cache.get(key, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
                return False
            row.mfa_recovery = [h for h in row.mfa_recovery if h != hashed]
            row.save(update_fields=["mfa_recovery"])
    user.mfa_last_step, user.mfa_recovery = row.mfa_last_step, row.mfa_recovery
    cache.delete(key)
    return True


def clear(user):
    user.mfa_enabled, user.mfa_secret, user.mfa_recovery, user.mfa_last_step = False, "", [], 0
    user.save(update_fields=["mfa_enabled", "mfa_secret", "mfa_recovery", "mfa_last_step"])
