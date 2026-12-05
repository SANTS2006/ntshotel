from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify
from apps.payments.models import Payment
from apps.reservations.services import BookingError

from .models import CashierShift, CashMovement

ZERO = Decimal("0")


def open_shift(*, user, branch, opening_balance, request=None):
    try:
        with transaction.atomic():
            shift = CashierShift.objects.create(tenant=user.tenant, branch=branch, cashier=user, opening_balance=opening_balance)
    except IntegrityError as exc:
        raise BookingError("You already have an open shift.") from exc
    log_action("shift.opened", request=request, user=user, branch=branch, resource=shift, new={"opening": str(opening_balance)})
    return shift


def drawer(user, branch):
    """The caller's open shift for this branch. Locked until the surrounding transaction ends, so a shift cannot
    close while cash is being recorded into it. All cash in or out goes through here."""
    shift = CashierShift.objects.select_for_update().filter(cashier=user, status=CashierShift.Status.OPEN).first()
    if shift is None:
        raise BookingError("Open a cashier shift before handling cash.")
    if shift.branch_id != branch.pk:
        raise BookingError("Your open shift is at another branch.")
    return shift


def totals(shift):
    """Cash that should be in the drawer, derived from the transactions linked to this shift."""
    def total(qs):
        return qs.aggregate(s=Sum("amount"))["s"] or ZERO

    sales = shift.sales.filter(method="cash")
    received = (total(shift.booking_payments.filter(status=Payment.Status.COMPLETED))
                + total(sales.filter(entry="payment")) - total(sales.filter(entry="reversal")))
    refunds = (total(shift.movements.filter(kind="refund")) + total(sales.filter(entry="refund"))
               + total(shift.booking_refunds.all()))
    expenses = total(shift.movements.filter(kind="expense"))
    return {"cash_received": received, "refunds": refunds, "expenses": expenses,
            "expected": shift.opening_balance + received - refunds - expenses}


def _lock_open(shift, user):
    shift = CashierShift.objects.select_for_update().get(pk=shift.pk)
    if shift.cashier_id != user.pk:
        raise BookingError("You can only operate your own shift.")
    if shift.status != CashierShift.Status.OPEN:
        raise BookingError("This shift is closed.")
    return shift


@transaction.atomic
def add_movement(shift, *, user, kind, amount, reason, request=None):
    shift = _lock_open(shift, user)
    if amount > totals(shift)["expected"]:
        raise BookingError("There is not enough cash in the drawer.")
    CashMovement.objects.create(tenant=shift.tenant, branch=shift.branch, shift=shift, kind=kind, amount=amount, reason=reason)
    log_action(f"shift.cash_{kind}", request=request, user=user, branch=shift.branch, resource=shift,
               new={"amount": str(amount), "reason": reason})
    return shift


@transaction.atomic
def close_shift(shift, *, user, actual_balance, notes="", request=None):
    shift = _lock_open(shift, user)
    shift.closed_at = timezone.now()
    t = totals(shift)
    shift.cash_received, shift.expected_balance = t["cash_received"], t["expected"]
    shift.actual_balance, shift.discrepancy = actual_balance, actual_balance - t["expected"]
    shift.status, shift.notes = CashierShift.Status.CLOSED, notes
    shift.save()
    notify(tenant=shift.tenant, branch=shift.branch, permission="payments.view_all", kind="shift_closed", exclude=user,
           title="Cashier shift awaiting approval", body=f"{user.email}, difference {shift.discrepancy}")
    log_action("shift.closed", request=request, user=user, branch=shift.branch, resource=shift,
               new={"expected": str(shift.expected_balance), "actual": str(actual_balance)})
    return shift


@transaction.atomic
def approve_shift(shift, *, user, request=None):
    shift = CashierShift.objects.select_for_update().get(pk=shift.pk)
    if shift.status != CashierShift.Status.CLOSED:
        raise BookingError("Only closed shifts can be approved.")
    if shift.cashier_id == user.pk:
        raise BookingError("You cannot approve your own shift.")
    shift.status, shift.approved_by, shift.approved_at = CashierShift.Status.APPROVED, user, timezone.now()
    shift.save()
    log_action("shift.approved", request=request, user=user, branch=shift.branch, resource=shift)
    return shift
