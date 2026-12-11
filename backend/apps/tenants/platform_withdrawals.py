"""The platform takes its subscription revenue out of its own Monime account.

Only money that paid platform invoices counts. It is never a hotel's money: the source account must be the platform's own
(PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID) and may not be any hotel's. One withdrawal at a time, an idempotency key, and the
balance is checked under a lock. The limit is this system's own record of what arrived, less what was sent.
"""
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit_logs.service import log_action
from apps.payments import monime
from apps.payments.payouts import PHONE, RETRY_WINDOW

from .models import BillingPayment, PlatformWithdrawal, Tenant

ZERO, CURRENCY = Decimal("0.00"), "SLE"


def _sum(qs):
    return qs.aggregate(s=Sum("amount"))["s"] or ZERO


def tell_platform(title, body):
    """Super and finance administrators hear about every withdrawal, so one they did not expect is noticed."""
    from apps.accounts.models import User
    from apps.notifications.email import platform_branded, send_email
    for mail in User.objects.filter(is_platform_admin=True, is_active=True, platform_role__in=("super", "finance")).values_list("email", flat=True):
        try:
            send_email(mail, title, platform_branded(title, body))
        except Exception:  # noqa: BLE001
            pass


def account():
    acct = settings.PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID
    if not acct or not monime.is_configured():
        raise ValidationError({"detail": "Set the platform's own Monime financial account first (PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID)."})
    if Tenant.objects.filter(settings__monime_financial_account_id=acct).exists():
        raise ValidationError({"detail": "The platform account is also set on a hotel. Platform and hotel money must stay apart."})
    return acct


def balance():
    received = _sum(BillingPayment.objects.filter(status="succeeded", currency=CURRENCY))
    done = _sum(PlatformWithdrawal.objects.filter(status="completed"))
    pending = _sum(PlatformWithdrawal.objects.filter(status__in=PlatformWithdrawal.OPEN))
    return {"currency": CURRENCY, "received": received, "withdrawn": done, "pending": pending, "available": max(received - done - pending, ZERO)}


def request_withdrawal(*, amount, provider_id, phone, idempotency_key, user, request=None):
    phone = phone.replace(" ", "")
    with transaction.atomic():
        # one balance check at a time: lock the newest row, or fall back to the table's unique open-row constraint
        earlier = PlatformWithdrawal.objects.select_for_update().filter(idempotency_key=idempotency_key).first()
        if earlier:
            if (earlier.amount, earlier.phone) != (amount, phone):
                raise ValidationError({"detail": "That request key was already used for a different withdrawal."})
            return earlier, False
        acct = account()
        if provider_id not in monime.MOMO_PROVIDERS:
            raise ValidationError({"provider_id": "Unknown mobile money provider."})
        if not PHONE.match(phone):
            raise ValidationError({"phone": "Enter the number as +232 followed by 8 digits."})
        if PlatformWithdrawal.objects.filter(status__in=PlatformWithdrawal.OPEN).exists():
            raise ValidationError({"detail": "A withdrawal is already being sent. Wait for it to finish."})
        available = balance()["available"]
        if amount <= 0 or amount > available:
            raise ValidationError({"amount": f"Only {available} {CURRENCY} can be withdrawn."})
        try:
            with transaction.atomic():
                w = PlatformWithdrawal.objects.create(number="PW-" + secrets.token_hex(5).upper(), amount=amount, provider_id=provider_id, phone=phone,
                                                     financial_account_id=acct, requested_by=user, idempotency_key=idempotency_key, sent_at=timezone.now())
        except IntegrityError as exc:
            raise ValidationError({"detail": "A withdrawal is already being sent."}) from exc
        log_action("platform_withdrawal.requested", request=request, user=user, resource=w, new={"amount": str(amount), "phone_ends": phone[-3:]})
        tell_platform("Platform withdrawal started", f"<p>{w.number}: {w.currency} {w.amount} to a number ending {phone[-3:]}, asked for by {user.email}.</p>")
    return _send(w), True


def _send(w):
    try:
        result = monime.create_payout(payout=w, financial_account_id=w.financial_account_id, kind="platformWithdrawal")
    except monime.MonimeError as exc:
        return _fail(w, "rejected_by_provider") if exc.definite else w  # unknown: stays "sending" until checked
    pid = str(result.get("id") or "")[:100]
    if not pid:
        return w
    PlatformWithdrawal.objects.filter(pk=w.pk, provider_payout_id="").update(provider_payout_id=pid, status="processing")
    w.refresh_from_db()
    return _apply(w, result)


def _apply(w, result):
    amount = result.get("amount") or {}
    if (amount.get("currency"), amount.get("value")) != (w.currency, monime.to_minor(w.amount)) or (result.get("metadata") or {}).get("platformWithdrawal") != w.id.hex:
        log_action("platform_withdrawal.mismatch", resource=w)
        return w
    if result.get("status") == "failed":
        return _fail(w, str((result.get("failureDetail") or {}).get("code") or "unknown")[:60])
    if result.get("status") == "completed":
        with transaction.atomic():
            w = PlatformWithdrawal.objects.select_for_update().get(pk=w.pk)
            if w.status in PlatformWithdrawal.OPEN:
                w.status, w.completed_at = "completed", timezone.now()
                w.save(update_fields=["status", "completed_at", "updated_at"])
                log_action("platform_withdrawal.completed", resource=w, new={"amount": str(w.amount)})
                tell_platform("Platform withdrawal completed", f"<p>{w.number} ({w.currency} {w.amount}) was sent.</p>")
    return w


@transaction.atomic
def _fail(w, code):
    w = PlatformWithdrawal.objects.select_for_update().get(pk=w.pk)
    if w.status in PlatformWithdrawal.OPEN:
        w.status, w.failure_code = "failed", code
        w.save(update_fields=["status", "failure_code", "updated_at"])
        log_action("platform_withdrawal.failed", resource=w, new={"code": code})
        tell_platform("Platform withdrawal failed", f"<p>{w.number} failed ({code}). The money was not sent.</p>")
    return w


def sync(w):
    if w.status not in PlatformWithdrawal.OPEN:
        return w
    if w.provider_payout_id:
        return _apply(w, monime.get_payout(w.provider_payout_id))
    if timezone.now() - w.sent_at < RETRY_WINDOW:
        return _send(w)
    raise ValidationError({"detail": "The outcome is unknown and too old to resend. Check the Monime dashboard."})
