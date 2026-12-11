"""A hotel takes its own money out: from its Monime financial account to its mobile money, by a Monime payout.

Real money leaves here, so:

* the platform must give the hotel its own financial account and switch withdrawals on; hotel staff can do neither;
* only a hotel-level person with payments.withdraw, who confirms with their password (and two-step code if they use one);
* the amount is limited to what this system saw arrive in that account, less everything already sent from it and less
  money still owed back to guests;
* one withdrawal at a time, the Idempotency-Key is the withdrawal id, and an unknown outcome is never "not sent".

The limit is this system's own record, not a balance read from Monime. If Monime holds less (its charges, or money
moved in its dashboard) it refuses the payout and the withdrawal is marked failed.
"""
import secrets
from decimal import Decimal
from html import escape

from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.audit_logs.service import log_action
from apps.guestcare.services import deliver
from apps.guestcare.models import Notification
from apps.notifications.email import branded, send_email
from apps.reservations.models import Reservation
from apps.tenants.models import Tenant

from . import monime
from .models import Payment, RefundPayout, Withdrawal
from .payouts import PHONE, RETRY_WINDOW
from .services import BookingError, refundable_amount

ZERO = Decimal("0.00")
CURRENCY = "SLE"  # the only currency Monime mobile money payouts are used for here


def account_of(tenant):
    """The hotel's own account, or BookingError saying why money cannot be taken out."""
    account = tenant.settings.get("monime_financial_account_id")
    if not (tenant.settings.get("monime_withdrawals_enabled") is True and account):
        raise BookingError("Withdrawals are not enabled for this hotel. Ask the platform administrator.")
    if tenant.status != Tenant.Status.ACTIVE:
        raise BookingError("This hotel is not active.")
    if tenant.currency != CURRENCY:
        raise BookingError("Mobile money withdrawals are available for SLE hotels only.")
    if Tenant.objects.filter(settings__monime_financial_account_id=account).exclude(pk=tenant.pk).exists():
        raise BookingError("This payment account is also set on another hotel. Ask the platform administrator.")
    if not monime.is_configured(tenant):
        raise BookingError("Monime is not configured.")
    return account


def _total(queryset):
    return queryset.aggregate(s=Sum("amount"))["s"] or ZERO


def _owed_to_guests(tenant, payments):
    """Money from this account that guests are still due back, so it cannot be taken out."""
    released = (Reservation.Status.CANCELLED, Reservation.Status.NO_SHOW, Reservation.Status.EXPIRED,
                Reservation.Status.REFUNDED)
    booked = (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID)
    candidates = Reservation.objects.filter(tenant=tenant, pk__in=payments.values("reservation_id"))
    credited = candidates.filter(status=Reservation.Status.CHECKED_OUT).annotate(
        folio_balance=Sum("folio__lines__amount")).filter(folio_balance__lt=0).values_list("pk", flat=True)
    due = candidates.filter(Q(status__in=released, amount_paid__gt=F("cancellation_fee"))
                            | Q(status__in=booked, amount_paid__gt=F("total"))
                            | Q(invoices__kind="credit_note") | Q(pk__in=list(credited))).distinct()
    return sum((min(refundable_amount(res), _total(payments.filter(reservation=res))) for res in due), ZERO)


def balance(tenant, account):
    payments = Payment.objects.filter(tenant=tenant, provider=Payment.Provider.MONIME, currency=CURRENCY,
                                      status=Payment.Status.COMPLETED, financial_account_id=account)
    received = _total(payments)
    # every refund sent by payout counts, whichever account its booking was first paid into: never overstate
    refunds = _total(RefundPayout.objects.filter(tenant=tenant, currency=CURRENCY,
                                                 status__in=(*RefundPayout.OPEN, RefundPayout.Status.COMPLETED)))
    withdrawn = _total(Withdrawal.objects.filter(tenant=tenant, financial_account_id=account,
                                                 status__in=(*Withdrawal.OPEN, Withdrawal.Status.COMPLETED)))
    owed = _owed_to_guests(tenant, payments)
    return {"currency": CURRENCY, "received": received, "refunds": refunds, "withdrawn": withdrawn,
            "owed_to_guests": owed, "available": max(received - refunds - withdrawn - owed, ZERO)}


def _tell(withdrawal, subject, intro):
    """Everyone who may withdraw hears about every withdrawal, so one made without them knowing is noticed."""
    holders = [u for u in User.objects.filter(tenant=withdrawal.tenant, is_active=True, is_customer=False,
                                              branch__isnull=True, role__isnull=False).select_related("role").prefetch_related("roles")
               # by any role they can switch into: a security notice must not depend on which one is active
               if any("payments.withdraw" in (r.permissions or []) for r in u.assigned_roles())]
    amount = f"{withdrawal.currency} {withdrawal.amount}"
    deliver([Notification(tenant=withdrawal.tenant, user=u, kind="withdrawal", title=f"{subject}: {amount}"[:150],
                          body=withdrawal.number) for u in holders], skip=("email",))
    who = withdrawal.requested_by.full_name or withdrawal.requested_by.email if withdrawal.requested_by else "-"
    body = (f"<p>{escape(intro)}</p><p>{escape(withdrawal.number)}: <b>{escape(amount)}</b> to a number ending "
            f"{escape(withdrawal.phone[-3:])}, asked for by {escape(who)}.</p>"
            "<p>If you did not expect this, change your password and contact the platform administrator.</p>")
    tenant, emails = withdrawal.tenant, [u.email for u in holders]

    def send():
        for email in emails:
            send_email(email, f"{tenant.name}: {subject.lower()}", branded(tenant, subject, body),
                       sender_name=tenant.name)
    transaction.on_commit(send, robust=True)


def _lock(withdrawal):
    return Withdrawal.objects.select_for_update(of=("self",)).select_related("tenant", "requested_by") \
        .get(pk=withdrawal.pk)


def request_withdrawal(tenant, *, amount, provider_id, phone, idempotency_key, user, request=None):
    """Record the withdrawal, then send it. Returns (withdrawal, created)."""
    phone = phone.replace(" ", "")
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)  # one balance check at a time
        earlier = Withdrawal.objects.filter(tenant=tenant, idempotency_key=idempotency_key).first()
        if earlier:
            if (earlier.amount, earlier.phone) != (amount, phone):
                raise BookingError("That request key was already used for a different withdrawal.")
            return earlier, False
        account = account_of(tenant)
        if provider_id not in monime.MOMO_PROVIDERS:
            raise BookingError("Unknown mobile money provider.")
        if not PHONE.match(phone):
            raise BookingError("Enter the number as +232 followed by 8 digits.")
        if amount <= 0:
            raise BookingError("The amount must be positive.")
        if Withdrawal.objects.filter(tenant=tenant, status__in=Withdrawal.OPEN).exists():
            raise BookingError("A withdrawal is already being sent. Wait for it to finish.")
        available = balance(tenant, account)["available"]
        if amount > available:
            raise BookingError(f"Only {available} {CURRENCY} can be withdrawn.")
        try:
            with transaction.atomic():
                withdrawal = Withdrawal.objects.create(
                    tenant=tenant, number="WD-" + secrets.token_hex(5).upper(), amount=amount, currency=CURRENCY,
                    provider_id=provider_id, phone=phone, financial_account_id=account, requested_by=user,
                    idempotency_key=idempotency_key, sent_at=timezone.now())
        except IntegrityError as exc:
            raise BookingError("A withdrawal is already being sent.") from exc
        log_action("withdrawal.requested", request=request, user=user, tenant=tenant, resource=withdrawal,
                   new={"amount": str(amount), "phone_ends": phone[-3:]})
        _tell(withdrawal, "Withdrawal started", "Money is being sent from your hotel's payment account.")
    return _send(withdrawal), True


def _send(withdrawal):
    """Call Monime outside any transaction. Safe to repeat inside the retry window: same Idempotency-Key."""
    if account_of(withdrawal.tenant) != withdrawal.financial_account_id:
        raise BookingError("The hotel's payment account has changed. Ask the platform administrator.")
    try:
        result = monime.create_payout(payout=withdrawal, financial_account_id=withdrawal.financial_account_id,
                                      kind="withdrawal", tenant=withdrawal.tenant)
    except monime.MonimeError as exc:
        if exc.definite:
            return _finish_failed(withdrawal, "rejected_by_provider")
        return withdrawal  # unknown: stays "sending" until checked
    provider_id = str(result.get("id") or "")[:100]
    if not provider_id:
        return withdrawal
    Withdrawal.objects.filter(pk=withdrawal.pk, provider_payout_id="").update(
        provider_payout_id=provider_id, status=Withdrawal.Status.PROCESSING)
    withdrawal.refresh_from_db()
    return _apply(withdrawal, result)


def _matches(withdrawal, result):
    amount = result.get("amount") or {}
    return ((amount.get("currency"), amount.get("value")) == (withdrawal.currency, monime.to_minor(withdrawal.amount))
            and (result.get("metadata") or {}).get("withdrawal") == withdrawal.id.hex)


def _apply(withdrawal, result):
    if not _matches(withdrawal, result):
        log_action("withdrawal.mismatch", tenant=withdrawal.tenant, resource=withdrawal)
        return withdrawal
    if result.get("status") == "failed":
        return _finish_failed(withdrawal, str((result.get("failureDetail") or {}).get("code") or "unknown")[:60])
    if result.get("status") != "completed":
        return withdrawal
    with transaction.atomic():
        withdrawal = _lock(withdrawal)
        if withdrawal.status in Withdrawal.OPEN:
            withdrawal.status, withdrawal.completed_at = Withdrawal.Status.COMPLETED, timezone.now()
            withdrawal.save(update_fields=["status", "completed_at", "updated_at"])
            log_action("withdrawal.completed", tenant=withdrawal.tenant, resource=withdrawal,
                       new={"amount": str(withdrawal.amount)})
            _tell(withdrawal, "Withdrawal completed", "Monime reports that the money was sent.")
    return withdrawal


@transaction.atomic
def _finish_failed(withdrawal, code):
    withdrawal = _lock(withdrawal)
    if withdrawal.status in Withdrawal.OPEN:
        withdrawal.status, withdrawal.failure_code = Withdrawal.Status.FAILED, code
        withdrawal.save(update_fields=["status", "failure_code", "updated_at"])
        log_action("withdrawal.failed", tenant=withdrawal.tenant, resource=withdrawal, new={"code": code})
        _tell(withdrawal, "Withdrawal failed", "Monime did not send the money, so it is still in the account.")
    return withdrawal


def sync(withdrawal):
    """Ask Monime what happened. Without a provider id, resend with the same key while Monime still remembers it."""
    if withdrawal.status not in Withdrawal.OPEN:
        return withdrawal
    if withdrawal.provider_payout_id:
        return _apply(withdrawal, monime.get_payout(withdrawal.provider_payout_id, tenant=withdrawal.tenant))
    if timezone.now() - withdrawal.sent_at < RETRY_WINDOW:
        return _send(withdrawal)
    raise BookingError("The outcome is unknown and too old to resend. Find the payout in the Monime dashboard and link it.")


def link(withdrawal, provider_payout_id, *, user, request=None):
    """Attach the Monime payout found in the dashboard. Accepted only if Monime says it is this very withdrawal."""
    if withdrawal.status != Withdrawal.Status.SENDING or withdrawal.provider_payout_id:
        raise BookingError("This withdrawal does not need linking.")
    result = monime.get_payout(provider_payout_id, tenant=withdrawal.tenant)
    if not _matches(withdrawal, result):
        raise BookingError("That Monime payout does not belong to this withdrawal.")
    Withdrawal.objects.filter(pk=withdrawal.pk).update(provider_payout_id=provider_payout_id[:100],
                                                       status=Withdrawal.Status.PROCESSING)
    withdrawal.refresh_from_db()
    log_action("withdrawal.linked", request=request, user=user, tenant=withdrawal.tenant, resource=withdrawal)
    return _apply(withdrawal, result)
