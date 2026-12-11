"""Refunds sent to mobile money through Monime payouts. Real money leaves the hotel here, so:

* the platform must enable it per hotel and give the hotel its own Monime financial account (hotel staff cannot);
* only money that arrived through Monime on that booking can go back this way;
* one person requests, a different person approves;
* the Idempotency-Key is the payout id, and an unknown outcome is never treated as "not sent".
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify
from apps.reservations.models import Reservation

from . import monime
from .models import Payment, RefundPayout
from .services import BookingError, _record_refund, refundable_amount

RETRY_WINDOW = timedelta(hours=23)  # Monime remembers idempotency keys for 24 hours
PHONE = re.compile(r"^\+232\d{8}$")


def _account(tenant):
    account = tenant.settings.get("monime_financial_account_id")
    if not (tenant.settings.get("monime_payouts_enabled") is True and account):
        raise BookingError("Sending refunds is not enabled for this hotel. Ask the platform administrator.")
    if not monime.is_configured(tenant):
        raise BookingError("Monime is not configured.")
    return account


def _lock_booking(pk):
    return Reservation.objects.select_for_update(of=("self",)).select_related("tenant", "branch", "guest").get(pk=pk)


def _lock(payout):
    return RefundPayout.objects.select_for_update().get(pk=payout.pk)


def sendable_amount(res):
    received = sum(Payment.objects.filter(reservation=res, provider="monime", status="completed")
                   .values_list("amount", flat=True), Decimal("0.00"))
    used = sum(RefundPayout.objects.filter(reservation=res, status__in=(*RefundPayout.OPEN, "completed"))
               .values_list("amount", flat=True), Decimal("0.00"))
    return max(min(received - used, refundable_amount(res)), Decimal("0.00"))


@transaction.atomic
def request_payout(reservation, *, amount, provider_id, phone, reason, user, request=None):
    res = _lock_booking(reservation.pk)
    _account(res.tenant)
    if res.currency != "SLE":
        raise BookingError("Mobile money payouts are available for SLE bookings only.")
    if provider_id not in monime.MOMO_PROVIDERS:
        raise BookingError("Unknown mobile money provider.")
    phone = phone.replace(" ", "")
    if not PHONE.match(phone):
        raise BookingError("Enter the number as +232 followed by 8 digits.")
    available = sendable_amount(res)
    if amount > available:
        raise BookingError(f"Only {available} {res.currency} received through Monime can be sent back on this booking.")
    try:
        with transaction.atomic():
            payout = RefundPayout.objects.create(
                tenant=res.tenant, branch=res.branch, reservation=res, amount=amount, currency=res.currency,
                provider_id=provider_id, phone=phone, reason=reason, requested_by=user)
    except IntegrityError as exc:
        raise BookingError("This booking already has a refund being sent.") from exc
    notify(tenant=res.tenant, branch=res.branch, permission="payments.refund", kind="payout_requested", exclude=user,
           title=f"Refund waiting for approval: {res.currency} {amount}", body=res.reference)
    log_action("payout.requested", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=payout,
               new={"amount": str(amount), "phone_ends": phone[-3:], "reason": reason})
    return payout


def approve(payout, *, user, request=None):
    """A second person approves; the money is then sent."""
    with transaction.atomic():
        res = _lock_booking(payout.reservation_id)
        payout = _lock(payout)
        if payout.status != RefundPayout.Status.REQUESTED:
            raise BookingError("This refund is not waiting for approval.")
        if payout.requested_by_id == user.pk:
            raise BookingError("Someone other than the requester must approve.")
        _account(res.tenant)
        # Re-check, since the booking may have changed. Release this request's own reservation of the money first.
        payout.status = RefundPayout.Status.CANCELLED
        payout.save(update_fields=["status"])
        if payout.amount > sendable_amount(res):
            raise BookingError("That amount is no longer refundable. Cancel this request and make a new one.")
        payout.status, payout.approved_by, payout.sent_at = RefundPayout.Status.SENDING, user, timezone.now()
        payout.save(update_fields=["status", "approved_by", "sent_at", "updated_at"])
        log_action("payout.approved", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=payout)
    return _send(payout)


def _send(payout):
    """Call Monime outside any transaction. Safe to repeat inside the retry window: same Idempotency-Key."""
    account = _account(payout.tenant)
    try:
        result = monime.create_payout(payout=payout, financial_account_id=account, tenant=payout.tenant)
    except monime.MonimeError as exc:
        if exc.definite:
            return _finish_failed(payout, "rejected_by_provider")
        return payout  # unknown: stays "sending" until checked
    provider_id = str(result.get("id") or "")[:100]
    if not provider_id:
        return payout
    RefundPayout.objects.filter(pk=payout.pk, provider_payout_id="").update(
        provider_payout_id=provider_id, status=RefundPayout.Status.PROCESSING)
    payout.refresh_from_db()
    return _apply(payout, result)


def _matches(payout, result):
    amount = result.get("amount") or {}
    return ((amount.get("currency"), amount.get("value")) == (payout.currency, monime.to_minor(payout.amount))
            and (result.get("metadata") or {}).get("refundPayout") == payout.id.hex)


def _apply(payout, result):
    if not _matches(payout, result):
        log_action("payout.mismatch", tenant=payout.tenant, branch=payout.branch, resource=payout)
        return payout
    if result.get("status") == "failed":
        return _finish_failed(payout, str((result.get("failureDetail") or {}).get("code") or "unknown")[:60])
    if result.get("status") != "completed":
        return payout
    with transaction.atomic():
        res = _lock_booking(payout.reservation_id)
        payout = _lock(payout)
        if payout.status == RefundPayout.Status.COMPLETED:
            return payout
        payout.status = RefundPayout.Status.COMPLETED  # before recording, so it no longer counts as reserved
        payout.save(update_fields=["status", "updated_at"])
        payout.refund = _record_refund(res, amount=payout.amount, method="mobile_money", reason=payout.reason,
                                       user=payout.approved_by, reference=payout.provider_payout_id)
        payout.save(update_fields=["refund", "updated_at"])
    return payout


@transaction.atomic
def _finish_failed(payout, code):
    payout = _lock(payout)
    if payout.status in (RefundPayout.Status.SENDING, RefundPayout.Status.PROCESSING):
        payout.status, payout.failure_code = RefundPayout.Status.FAILED, code
        payout.save(update_fields=["status", "failure_code", "updated_at"])
        notify(tenant=payout.tenant, branch=payout.branch, permission="payments.refund", kind="payout_failed",
               title="A refund could not be sent", body=f"{payout.reservation.reference}: {code}")
        log_action("payout.failed", tenant=payout.tenant, branch=payout.branch, resource=payout, new={"code": code})
    return payout


def sync(payout):
    """Ask Monime what happened. Without a provider id, resend with the same key while Monime still remembers it."""
    if payout.status not in (RefundPayout.Status.SENDING, RefundPayout.Status.PROCESSING):
        return payout
    if payout.provider_payout_id:
        return _apply(payout, monime.get_payout(payout.provider_payout_id, tenant=payout.tenant))
    if timezone.now() - payout.sent_at < RETRY_WINDOW:
        return _send(payout)
    raise BookingError("The outcome is unknown and too old to resend. Find the payout in the Monime dashboard and link it.")


def link(payout, provider_payout_id, *, user, request=None):
    """Attach the Monime payout found in the dashboard. Accepted only if Monime says it is this very refund."""
    if payout.status != RefundPayout.Status.SENDING or payout.provider_payout_id:
        raise BookingError("This refund does not need linking.")
    result = monime.get_payout(provider_payout_id, tenant=payout.tenant)
    if not _matches(payout, result):
        raise BookingError("That Monime payout does not belong to this refund.")
    RefundPayout.objects.filter(pk=payout.pk).update(provider_payout_id=provider_payout_id[:100],
                                                     status=RefundPayout.Status.PROCESSING)
    payout.refresh_from_db()
    log_action("payout.linked", request=request, user=user, tenant=payout.tenant, branch=payout.branch, resource=payout)
    return _apply(payout, result)


@transaction.atomic
def cancel(payout, *, user, request=None):
    payout = _lock(payout)
    if payout.status != RefundPayout.Status.REQUESTED:
        raise BookingError("Only a refund that has not been sent can be cancelled.")
    payout.status = RefundPayout.Status.CANCELLED
    payout.save(update_fields=["status", "updated_at"])
    log_action("payout.cancelled", request=request, user=user, tenant=payout.tenant, branch=payout.branch, resource=payout)
    return payout
