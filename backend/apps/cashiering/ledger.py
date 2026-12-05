"""Restaurant and event money. Callers lock the sale (order or event) row before calling."""
from django.db import transaction

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify
from apps.notifications.email import send_receipt_email
from apps.payments.services import _code
from apps.reservations.services import BookingError

from . import services
from .models import CashierShift, SalePayment


def _write(*, tenant, branch, target, **fields):
    return SalePayment.objects.create(tenant=tenant, branch=branch, currency=tenant.currency, number=_code("RC-"),
                                      **target, **fields)


def _require_reference(method, reference):
    if method != "cash" and not reference.strip():
        raise BookingError("A transaction reference is required for non-cash payments.")


def record(*, sale, amount, method, reference="", user):
    """sale: {"order": order} or {"event": booking}"""
    obj = next(iter(sale.values()))
    _require_reference(method, reference)
    shift = services.drawer(user, obj.branch) if method == "cash" else None
    entry = _write(tenant=obj.tenant, branch=obj.branch, target=sale, amount=amount, method=method,
                   reference=reference.strip(), recorded_by=user, shift=shift)
    _email(entry)
    return entry


def _target(entry):
    return {"order": entry.order} if entry.order_id else {"event": entry.event}


def _lock_payment(entry):
    """Lock the sale first (same order as payments), then re-read the entry."""
    model = type(entry.order if entry.order_id else entry.event)
    model.objects.select_for_update().get(pk=entry.order_id or entry.event_id)
    entry = SalePayment.objects.select_related("tenant", "branch").get(pk=entry.pk)
    if entry.entry != "payment":
        raise BookingError("Only payments can be reversed or refunded.")
    return entry


def _remaining(entry):
    return entry.amount - sum(c.amount for c in entry.corrections.all())


def _announce(row, user):
    notify(tenant=row.tenant, branch=row.branch, permission="payments.view_all", kind=f"sale_{row.entry}", exclude=user,
           title=f"Payment {row.entry}: {row.currency} {row.amount}", body=row.reason)


@transaction.atomic
def reverse(entry, *, user, reason, request=None):
    """Undo a payment recorded by mistake. For cash, only while the shift that took it is still open."""
    entry = _lock_payment(entry)
    if entry.corrections.exists():
        raise BookingError("This payment was already reversed or refunded.")
    if entry.shift_id:
        shift = CashierShift.objects.select_for_update().get(pk=entry.shift_id)
        if shift.status != "open":
            raise BookingError("The shift that took this cash is closed. Make a refund instead.")
    row = _write(tenant=entry.tenant, branch=entry.branch, target=_target(entry), entry="reversal", original=entry,
                 amount=entry.amount, method=entry.method, reason=reason, recorded_by=user, shift_id=entry.shift_id)
    log_action("sale.reversed", request=request, user=user, branch=row.branch, resource=entry,
               new={"amount": str(row.amount), "reason": reason})
    _announce(row, user)
    return row


@transaction.atomic
def refund(entry, *, user, amount, reason, method="", reference="", request=None):
    entry = _lock_payment(entry)
    if amount > _remaining(entry):
        raise BookingError("The refund exceeds what is left of this payment.")
    method = method or entry.method
    _require_reference(method, reference)
    shift = None
    if method == "cash":
        shift = services.drawer(user, entry.branch)
        if amount > services.totals(shift)["expected"]:
            raise BookingError("There is not enough cash in your drawer.")
    row = _write(tenant=entry.tenant, branch=entry.branch, target=_target(entry), entry="refund", original=entry,
                 amount=amount, method=method, reference=reference.strip(), reason=reason, recorded_by=user, shift=shift)
    log_action("sale.refunded", request=request, user=user, branch=row.branch, resource=entry,
               new={"amount": str(amount), "reason": reason, "method": method})
    _announce(row, user)
    _email(row)
    return row


def _email(row):
    """Event clients with an email address get their receipt; restaurant orders have no customer email."""
    if row.event_id and row.event.client_email:
        transaction.on_commit(lambda: send_receipt_email(row))
