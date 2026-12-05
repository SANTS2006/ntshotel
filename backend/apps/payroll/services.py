"""Payroll: preview -> submit -> approve (by someone else) -> pay. No statutory tax tables and no pro-rating."""
import calendar
from datetime import date
from html import escape
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.guestcare.models import Notification
from apps.guestcare.services import deliver, notify, notify_user
from apps.hr.models import Employee
from apps.notifications.email import branded, send_email
from apps.reservations.services import BookingError

from .models import Adjustment, PayrollPeriod, Payslip, SalaryStructure


def _q(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _not_own(employee, actor):
    if employee.user_id == actor.pk:
        raise BookingError("You cannot set your own pay.")


def set_salary(*, employee, effective_from, basic, components, actor, request=None):
    _not_own(employee, actor)
    structure = SalaryStructure.objects.create(
        tenant=employee.tenant, employee=employee, effective_from=effective_from, basic=basic, created_by=actor,
        components=[{**c, "value": str(c["value"])} for c in components])
    log_action("payroll.salary_set", request=request, user=actor, resource=structure,
               new={"employee": str(employee.pk), "basic": str(basic)})
    return structure


def current_structure(employee, on):
    return employee.salaries.filter(effective_from__lte=on).order_by("-effective_from", "-created_at").first()


def calculate(structure, adjustments):
    lines = []
    for c in structure.components:
        value = Decimal(c["value"])
        amount = _q(structure.basic * value / 100) if c["calc"] == "percent" else _q(value)
        lines.append({"name": c["name"], "kind": c["kind"], "amount": str(amount)})
    lines += [{"name": a.name, "kind": a.kind, "amount": str(a.amount)} for a in adjustments]
    total = lambda kind: sum((Decimal(x["amount"]) for x in lines if x["kind"] == kind), Decimal("0"))  # noqa: E731
    earnings, deductions = total("earning"), total("deduction")
    return lines, earnings, deductions, _q(structure.basic + earnings - deductions)


def _lock(period):
    return PayrollPeriod.objects.select_for_update().select_related("tenant").get(pk=period.pk)


def _require(period, status):
    if period.status != status:
        raise BookingError(f"This action needs a {status} payroll; this one is {period.status}.")


def create_period(*, tenant, year, month, actor):
    try:
        with transaction.atomic():
            period = PayrollPeriod.objects.create(tenant=tenant, year=year, month=month, prepared_by=actor)
            _generate(period)
    except IntegrityError as exc:
        raise BookingError("Payroll for that month already exists.") from exc
    return period


def _generate(period):
    """(Re)build every payslip of a draft period."""
    first = date(period.year, period.month, 1)
    last = date(period.year, period.month, calendar.monthrange(period.year, period.month)[1])
    period.payslips.all().delete()
    employees = Employee.objects.filter(tenant=period.tenant, hire_date__lte=last, user__is_active=True) \
        .exclude(end_date__lt=first).select_related("user")
    for employee in employees:
        structure = current_structure(employee, last)
        if structure is None:
            continue
        lines, earnings, deductions, net = calculate(structure, period.adjustments.filter(employee=employee))
        if net < 0:
            raise BookingError(f"Deductions exceed pay for {employee.user.full_name or employee.employee_number}.")
        Payslip.objects.create(tenant=period.tenant, period=period, employee=employee, currency=period.tenant.currency,
                               basic=structure.basic, earnings=earnings, deductions=deductions, net=net, lines=lines)


@transaction.atomic
def regenerate(period, *, actor):
    period = _lock(period)
    _require(period, "draft")
    period.prepared_by = actor
    period.save(update_fields=["prepared_by", "updated_at"])
    _generate(period)
    return period


@transaction.atomic
def add_adjustment(period, *, employee, name, kind, amount, actor, request=None):
    period = _lock(period)
    _require(period, "draft")
    _not_own(employee, actor)
    if employee.tenant_id != period.tenant_id:
        raise BookingError("Invalid employee.")
    if not period.payslips.filter(employee=employee).exists():
        raise BookingError("That employee is not on this payroll.")
    Adjustment.objects.create(tenant=period.tenant, period=period, employee=employee, name=name, kind=kind,
                              amount=amount, created_by=actor)
    period.prepared_by = actor  # whoever changed the figures cannot approve them
    period.save(update_fields=["prepared_by", "updated_at"])
    _generate(period)
    log_action("payroll.adjustment", request=request, user=actor, resource=period,
               new={"employee": str(employee.pk), "kind": kind, "amount": str(amount)})
    return period


@transaction.atomic
def submit(period, *, actor, request=None):
    period = _lock(period)
    _require(period, "draft")
    if not period.payslips.exists():
        raise BookingError("There is nobody to pay: add employees with salary structures first.")
    period.status = "submitted"
    period.save(update_fields=["status", "updated_at"])
    notify(tenant=period.tenant, branch=None, permission="payroll.manage", kind="payroll_submitted", exclude=actor,
           title=f"Payroll {period.year}-{period.month:02d} awaiting approval")
    log_action("payroll.submitted", request=request, user=actor, resource=period)
    return period


@transaction.atomic
def decide(period, approve, *, actor, request=None):
    period = _lock(period)
    _require(period, "submitted")
    if approve:
        if period.prepared_by_id == actor.pk or period.adjustments.filter(created_by=actor).exists():
            raise BookingError("Payroll must be approved by someone other than its preparer.")
        period.status, period.approved_by, period.approved_at = "approved", actor, timezone.now()
        deliver([
            Notification(tenant=period.tenant, user=p.employee.user, kind="payslip",
                         title=f"Payslip ready for {period.year}-{period.month:02d}")
            for p in period.payslips.select_related("employee__user")])
    else:
        period.status = "draft"
    period.save()
    log_action("payroll.approved" if approve else "payroll.returned", request=request, user=actor, resource=period)
    return period


@transaction.atomic
def pay(payslip, *, method, reference="", actor, request=None):
    period = _lock(payslip.period)
    payslip = Payslip.objects.select_for_update().get(pk=payslip.pk)
    _require(period, "approved")
    if payslip.paid_at:
        raise BookingError("This payslip is already paid.")
    if method != "cash" and not reference.strip():
        raise BookingError("A transaction reference is required for non-cash payments.")
    payslip.paid_at, payslip.payment_method, payslip.payment_reference, payslip.paid_by = \
        timezone.now(), method, reference.strip(), actor
    payslip.save()
    if not period.payslips.filter(paid_at__isnull=True).exists():
        period.status = "paid"
        period.save(update_fields=["status", "updated_at"])
    log_action("payroll.paid", request=request, user=actor, resource=payslip, new={"net": str(payslip.net), "method": method})
    _tell_paid(payslip, period)
    return payslip


def _tell_paid(payslip, period):
    user, tenant = payslip.employee.user, payslip.tenant
    month = f"{calendar.month_name[period.month]} {period.year}"
    notify_user(user, "salary_paid", "Your salary was paid", month, skip=("email",))
    body = (f"<p>Hello {escape(user.full_name or user.email)},</p>"
            f"<p>Your pay for {month}, <b>{payslip.currency} {payslip.net}</b>, was recorded as paid by "
            f"{escape(payslip.payment_method.replace('_', ' '))}.</p><p>Your payslip is under My work.</p>")
    transaction.on_commit(lambda: send_email(user.email, f"{tenant.name}: salary for {month}",
                                             branded(tenant, "Salary paid", body), sender_name=tenant.name),
                          robust=True)
