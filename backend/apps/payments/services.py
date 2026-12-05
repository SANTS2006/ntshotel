"""Payment lifecycle. A payment is only ever marked completed by (a) authorised staff for manual money, or
(b) a server-side status check against Monime. Front-end redirects and webhook bodies are never trusted."""
import secrets
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from html import escape

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.cashiering.services import drawer, totals
from apps.frontdesk import services as fd
from apps.frontdesk.models import Folio, FolioLine
from apps.guestcare.services import notify, notify_user
from apps.notifications.email import send_email
from apps.reservations import emails as booking_emails
from apps.reservations.models import BookingActivity, Reservation

from . import monime
from .invoice import net_credit
from .models import BookingRefund, Payment, Receipt, RefundPayout

BookingError = fd.BookingError
HOLD_ON_PAYMENT = timedelta(minutes=30)
MAX_HOLD = timedelta(minutes=60)
UNPAYABLE = (Reservation.Status.CANCELLED, Reservation.Status.EXPIRED, Reservation.Status.NO_SHOW,
             Reservation.Status.REFUNDED, Reservation.Status.CHECKED_OUT)


def _code(prefix):
    return prefix + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(10))


FEE_STATUSES = (Reservation.Status.CANCELLED, Reservation.Status.NO_SHOW)


def _fee_owed(res):
    """What is still owed on a finished booking: an unpaid cancellation fee or stay, after credit and debit notes."""
    if res.status in FEE_STATUSES:
        return max(res.cancellation_fee - net_credit(res) - res.amount_paid, Decimal("0"))
    if res.status == Reservation.Status.CHECKED_OUT:
        folio = Folio.objects.filter(reservation=res).first()
        if folio:
            return max(Decimal(folio.balance) - net_credit(res), Decimal("0"))
    return Decimal("0")


def owed(res):
    """What can still be taken for a booking: the open folio, an unpaid fee or stay, or the rest of the total."""
    folio = Folio.objects.filter(reservation=res, status=Folio.Status.OPEN).first()
    if folio:
        amount = Decimal(folio.balance)
    elif res.status in UNPAYABLE:
        amount = _fee_owed(res)
    else:
        amount = res.total - res.amount_paid
    return max(amount, Decimal("0.00"))


def _apply_to_booking(payment, res, user):
    """Reflect a completed payment on the folio or reservation. Caller holds a lock on `res`."""
    folio = Folio.objects.filter(reservation=res, status=Folio.Status.OPEN).first()
    if folio:
        line, _ = fd.record_payment(folio, payment.amount, payment.method, user=user)  # also bumps amount_paid
        payment.folio_line = line
        return
    if res.status in UNPAYABLE:
        owed = _fee_owed(res)
        res.amount_paid += payment.amount  # we hold the money, so it must be refundable
        res.save(update_fields=["amount_paid", "updated_at"])
        closed = Folio.objects.filter(reservation=res).first()
        if closed:  # shows as a credit on the finished stay
            payment.folio_line = FolioLine.objects.create(
                tenant=res.tenant, branch=res.branch, folio=closed, kind=FolioLine.Kind.PAYMENT,
                description=f"Payment ({payment.method})", amount=-payment.amount, method=payment.method, created_by=user)
        if payment.amount > owed:
            payment.needs_review = True
            payment.review_note = f"Received after reservation became {res.status}; refund or rebook manually."
        return
    old = res.status
    res.amount_paid += payment.amount
    if res.status in (Reservation.Status.PENDING, Reservation.Status.AWAITING_PAYMENT, Reservation.Status.PARTIALLY_PAID,
                      Reservation.Status.CONFIRMED):
        res.status = Reservation.Status.CONFIRMED if res.amount_paid >= res.total else Reservation.Status.PARTIALLY_PAID
        res.hold_expires_at = None
    res.save(update_fields=["amount_paid", "status", "hold_expires_at", "updated_at"])
    if old in (Reservation.Status.PENDING, Reservation.Status.AWAITING_PAYMENT) and res.status != old:
        booking_emails.confirmed(res)  # the first payment is what confirms an online booking
    BookingActivity.objects.create(tenant=res.tenant, reservation=res, action="payment_received", user=user,
                                   from_status=old, to_status=res.status, note=f"{payment.reference} {payment.amount}")


def _finalise(payment, res, *, user=None, request=None):
    _apply_to_booking(payment, res, user)
    payment.status, payment.completed_at = Payment.Status.COMPLETED, timezone.now()
    payment.save()
    receipt = Receipt.objects.create(tenant=payment.tenant, branch=payment.branch, payment=payment, reservation=res,
                                     number=_code("RC-"))
    title = "Payment needs review" if payment.needs_review else "Payment received"
    notify(tenant=payment.tenant, branch=payment.branch, permission="payments.view_all", exclude=user,
           kind="payment_review" if payment.needs_review else "payment_received",
           title=title, body=f"{res.reference}: {payment.currency} {payment.amount}")
    notify_user(res.guest.user, "payment_received", "We received your payment", f"{res.reference}: {payment.currency} {payment.amount}")
    log_action("payment.completed", request=request, user=user, tenant=payment.tenant, branch=payment.branch,
               resource=payment, new={"reference": payment.reference, "amount": str(payment.amount),
                                      "method": payment.method, "needs_review": payment.needs_review})
    transaction.on_commit(lambda: _email_receipt(receipt))
    return receipt


def _email_receipt(receipt):
    res, p, t = receipt.reservation, receipt.payment, receipt.reservation.tenant
    if not res.guest.email:
        return
    html = (f'<div style="font-family:Arial,sans-serif"><h2 style="color:{escape(t.primary_color)}">{escape(t.name)}</h2>'
            f"<p>Hello {escape(res.guest.full_name)}, we received <b>{p.currency} {p.amount}</b> for booking "
            f"<b>{res.reference}</b>.</p><p>Receipt number: <b>{receipt.number}</b></p></div>")
    send_email(res.guest.email, f"{t.name}: payment receipt {receipt.number}", html, sender_name=t.name)


@transaction.atomic
def record_manual_payment(reservation, amount, method, *, user, idempotency_key=None, external_reference="", request=None):
    """Cash / verified transfer entered by authorised staff. Returns (payment, created)."""
    res = Reservation.objects.select_for_update().select_related("tenant", "guest").get(pk=reservation.pk)
    if idempotency_key:
        existing = Payment.objects.filter(tenant=res.tenant, idempotency_key=idempotency_key).first()
        if existing:
            if existing.reservation_id != res.pk or existing.amount != Decimal(amount):
                raise BookingError("Idempotency key was already used for a different payment.")
            return existing, False
    if Decimal(amount) <= 0:
        raise BookingError("Payment must be positive.")
    if method != "cash" and not external_reference.strip():
        raise BookingError("A transaction reference is required for non-cash payments.")
    if (res.status in UNPAYABLE and Decimal(amount) > _fee_owed(res)
            and not Folio.objects.filter(reservation=res, status=Folio.Status.OPEN).exists()):
        raise BookingError(f"Cannot take payment on a {res.status} reservation.")
    payment = Payment(tenant=res.tenant, branch=res.branch, reservation=res, reference=_code("PAY-"),
                      provider=Payment.Provider.MANUAL, method=method, amount=Decimal(amount), currency=res.currency,
                      idempotency_key=idempotency_key, external_reference=external_reference.strip(), recorded_by=user)
    if method == "cash":
        payment.shift = drawer(user, res.branch)
    payment.save()
    _finalise(payment, res, user=user, request=request)
    return payment, True


def amount_due_online(res):
    """Server-side amount: the deposit on first payment, otherwise the remaining balance. An online booking keeps the
    deposit share it was made with."""
    balance = res.total - res.amount_paid
    percent = res.deposit_percent if res.payment_option else Decimal(str(res.tenant.settings.get("deposit_percent", 100)))
    if res.amount_paid == 0 and 0 < percent < 100:
        return (res.total * percent / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return balance


def start_online_payment(reservation, *, user=None, request=None):
    """Create (or reuse) a Monime checkout session. The provider call happens outside the DB transaction."""
    with transaction.atomic():
        res = Reservation.objects.select_for_update().select_related("tenant", "branch").get(pk=reservation.pk)
        tenant = res.tenant
        if not tenant.settings.get("online_payments_enabled"):
            raise BookingError("This hotel does not accept online payments.")
        if not monime.is_configured():
            raise BookingError("Online payments are not configured.")
        if res.currency not in monime.SUPPORTED_CURRENCIES:
            raise BookingError("Online payments support SLE and USD only.")
        now = timezone.now()
        if res.status in UNPAYABLE or (res.status == Reservation.Status.AWAITING_PAYMENT
                                       and res.hold_expires_at and res.hold_expires_at <= now):
            raise BookingError("This reservation can no longer be paid. Please book again.")
        amount = amount_due_online(res)
        if amount <= 0:
            raise BookingError("Nothing is due.")
        payment = Payment.objects.filter(reservation=res, provider=Payment.Provider.MONIME,
                                         status=Payment.Status.PENDING).first()
        if payment and payment.amount != amount:
            raise BookingError("A payment is already in progress. Complete or let it expire first.")
        if payment is None:
            try:
                payment = Payment.objects.create(
                    tenant=tenant, branch=res.branch, reservation=res, reference=_code("PAY-"),
                    provider=Payment.Provider.MONIME, method="online", amount=amount, currency=res.currency)
            except IntegrityError as exc:
                raise BookingError("A payment is already in progress.") from exc
        if res.hold_expires_at:
            res.hold_expires_at = min(max(res.hold_expires_at, now + HOLD_ON_PAYMENT), res.created_at + MAX_HOLD)
            res.save(update_fields=["hold_expires_at", "updated_at"])
    if payment.checkout_url:
        return payment

    back = f"{settings.BACKEND_URL.rstrip('/')}/api/v1/payments/monime/return/{payment.reference}/"
    account = tenant.settings.get("monime_financial_account_id")
    session = monime.create_checkout_session(  # retry-safe: Idempotency-Key = payment id
        payment=payment, title=f"{tenant.name} booking {res.reference}", success_url=back,
        cancel_url=f"{back}?cancelled=1", color=tenant.primary_color, financial_account_id=account)
    payment.provider_session_id, payment.checkout_url = session["id"], session["redirectUrl"]
    payment.financial_account_id = str(account or "")[:100]
    payment.save(update_fields=["provider_session_id", "checkout_url", "financial_account_id", "updated_at"])
    log_action("payment.initiated", request=request, user=user, tenant=tenant, branch=res.branch, resource=payment,
               new={"amount": str(payment.amount)})
    return payment


def sync_monime_payment(payment):
    """Ask Monime for the truth and apply it once. Safe to call repeatedly (webhook, return page, reconciliation)."""
    if payment.provider != Payment.Provider.MONIME or not payment.provider_session_id:
        return payment
    session = monime.get_checkout_session(payment.provider_session_id)
    with transaction.atomic():
        res = Reservation.objects.select_for_update().select_related("tenant", "guest").get(pk=payment.reservation_id)
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        status = session.get("status")
        # A late "completed" must still be honoured if we had given up on the session.
        if payment.status == Payment.Status.COMPLETED or payment.status == Payment.Status.REVERSED:
            return payment
        mismatch_closed = payment.reviewed_at is not None
        if status == "completed":
            total = monime.session_total_minor(session)
            if mismatch_closed and (session.get("reference") != payment.reference
                                    or total != (payment.currency, monime.to_minor(payment.amount))):
                return payment  # someone already dealt with it; do not raise it again
            if session.get("reference") != payment.reference or total != (payment.currency, monime.to_minor(payment.amount)):
                payment.needs_review = True
                payment.review_note = "Provider session does not match the expected reference/amount."
                payment.save(update_fields=["needs_review", "review_note", "updated_at"])
                log_action("payment.mismatch", tenant=payment.tenant, branch=payment.branch, resource=payment)
                return payment
            payment.provider_order_number = str(session.get("orderNumber") or "")[:100]
            _finalise(payment, res)
        elif status in ("cancelled", "expired") and payment.status == Payment.Status.PENDING:
            payment.status = status
            payment.save(update_fields=["status", "updated_at"])
    return payment


@transaction.atomic
def resolve_review(payment, resolution, *, user, request=None):
    """Close a flagged payment once someone has dealt with it. This records the decision; it never moves money."""
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if not payment.needs_review:
        raise BookingError("This payment is not waiting for review.")
    if not resolution.strip():
        raise BookingError("Say what was done about it.")
    payment.needs_review = False
    payment.reviewed_at, payment.reviewed_by, payment.review_resolution = timezone.now(), user, resolution.strip()
    if payment.status == Payment.Status.PENDING:
        payment.status = Payment.Status.FAILED  # never applied; let the guest start a new checkout
    payment.save()
    log_action("payment.review_resolved", request=request, user=user, tenant=payment.tenant, branch=payment.branch,
               resource=payment, new={"resolution": payment.review_resolution, "status": payment.status})
    return payment


def refundable_amount(res):
    """After a stay: the credit on the folio. Without a stay: money held beyond any cancellation fee."""
    # money already on its way back through a payout is not available a second time
    sending = sum(RefundPayout.objects.filter(reservation=res, status__in=RefundPayout.OPEN)
                  .values_list("amount", flat=True), Decimal("0.00"))
    return max(_held_for_guest(res) - sending, Decimal("0.00"))


def _held_for_guest(res):
    folio = Folio.objects.filter(reservation=res).first()
    if folio:
        return max(net_credit(res) - Decimal(folio.balance), Decimal("0.00"))
    if res.status in (Reservation.Status.CANCELLED, Reservation.Status.NO_SHOW, Reservation.Status.EXPIRED,
                      Reservation.Status.REFUNDED):
        fee = max(res.cancellation_fee - net_credit(res), Decimal("0.00"))
        return max(res.amount_paid - fee, Decimal("0.00"))
    if res.status in (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID):
        return max(res.amount_paid - res.total, Decimal("0.00"))  # paid more than the booking now costs
    return Decimal("0.00")


@transaction.atomic
def refund_booking(reservation, *, amount, method, reason, user, reference="", request=None):
    """Record money returned by staff: cash from the drawer, or a transfer made outside the system (with its
    reference). Mobile money sent *by* the system goes through apps.payments.payouts instead."""
    res = Reservation.objects.select_for_update(of=("self",)).select_related("tenant", "branch", "guest") \
        .get(pk=reservation.pk)
    available = refundable_amount(res)
    if amount > available:
        raise BookingError(f"Only {available} {res.currency} can be refunded. "
                           "Cancel the booking first if it is still active.")
    if method != "cash" and not reference.strip():
        raise BookingError("A transaction reference is required for non-cash refunds.")
    shift = None
    if method == "cash":
        shift = drawer(user, res.branch)
        if amount > totals(shift)["expected"]:
            raise BookingError("There is not enough cash in your drawer.")
    return _record_refund(res, amount=amount, method=method, reason=reason, user=user, reference=reference,
                          shift=shift, request=request)


def _record_refund(res, *, amount, method, reason, user, reference, shift=None, request=None):
    """Write the refund and reflect it on the folio and booking. Caller holds a lock on `res`."""
    refund = BookingRefund.objects.create(
        tenant=res.tenant, branch=res.branch, reservation=res, number=_code("RF-"), amount=amount, currency=res.currency,
        method=method, reference=reference.strip(), reason=reason, recorded_by=user, shift=shift)
    folio = Folio.objects.select_for_update().filter(reservation=res).first()
    if folio:  # written directly: a refund may follow check-out, when the folio is closed to new charges
        FolioLine.objects.create(tenant=res.tenant, branch=res.branch, folio=folio, kind=FolioLine.Kind.REFUND,
                                 description=f"Refund {refund.number}", amount=amount, method=method, created_by=user)
    res.amount_paid = max(res.amount_paid - amount, Decimal("0.00"))
    if res.status == Reservation.Status.CANCELLED and res.amount_paid == 0:
        res.status = Reservation.Status.REFUNDED
    res.save(update_fields=["amount_paid", "status", "updated_at"])
    BookingActivity.objects.create(tenant=res.tenant, reservation=res, action="refunded", user=user,
                                   to_status=res.status, note=f"{refund.number} {amount} {reason}"[:300])
    notify_user(res.guest.user, "refund", "A refund was recorded", f"{res.reference}: {res.currency} {amount}",
                skip=("email",))
    booking_emails.refunded(refund)
    notify(tenant=res.tenant, branch=res.branch, permission="payments.view_all", kind="booking_refund", exclude=user,
           title=f"Booking refund: {res.currency} {amount}", body=res.reference)
    log_action("booking.refunded", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=refund,
               new={"amount": str(amount), "method": method, "reason": reason})
    return refund
