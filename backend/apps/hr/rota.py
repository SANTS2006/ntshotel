"""Staff rota (planned shifts) and leave balances."""
from datetime import date, datetime, timedelta

from django.db import transaction

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify_user
from apps.reservations.services import BookingError

from .models import Employee, PublicHoliday, RosterShift

# leave kind -> hotel setting holding the yearly entitlement in working days (0 or unset = not limited)
ENTITLEMENTS = {"annual": "annual_leave_days", "sick": "sick_leave_days"}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_REST_DAYS = "sat,sun"


def parse_rest_days(text):
    """"tue, wed" -> "tue,wed". "none" means every day is a working day. Raises ValueError otherwise."""
    names = [x.strip().lower()[:3] for x in text.split(",") if x.strip()]
    if names in ([], ["non"]):
        return "none" if names else ""
    if any(n not in WEEKDAYS for n in names) or len(set(names)) == len(WEEKDAYS):
        raise ValueError("Use day names such as sat,sun - or none.")
    return ",".join(d for d in WEEKDAYS if d in names)


def working_dates(employee, start, end):
    """The days in a period that count as leave: not the person's rest days and not a public holiday."""
    text = employee.rest_days or employee.tenant.settings.get("leave_rest_days") or DEFAULT_REST_DAYS
    rest = {WEEKDAYS.index(n) for n in text.split(",") if n in WEEKDAYS}
    holidays = set(PublicHoliday.objects.filter(tenant_id=employee.tenant_id, date__range=(start, end))
                   .values_list("date", flat=True))
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [d for d in days if d.weekday() not in rest and d not in holidays]


def counted_dates(leave):
    """Dates a leave request uses up: those fixed at approval, otherwise worked out from today's calendar."""
    if leave.counted is not None:
        return [date.fromisoformat(d) for d in leave.counted]
    return working_dates(leave.employee, leave.start_date, leave.end_date)


def span(day, start, end):
    """Start and end of a shift; an end at or before the start means it finishes the next day."""
    first = datetime.combine(day, start)
    last = datetime.combine(day, end)
    return first, last if last > first else last + timedelta(days=1)


def hours(shift):
    first, last = span(shift.date, shift.start_time, shift.end_time)
    return round((last - first).total_seconds() / 3600, 2)


@transaction.atomic
def add_shift(*, employee, day, start, end, note="", actor, request=None):
    employee = Employee.objects.select_for_update(of=("self",)).select_related("user").get(pk=employee.pk)
    if start == end:
        raise BookingError("A shift needs a start and a different end time.")
    if day < employee.hire_date or (employee.end_date and day > employee.end_date) or not employee.user.is_active:
        raise BookingError("This person is not employed on that date.")
    if employee.leave_requests.filter(status="approved", start_date__lte=day, end_date__gte=day).exists():
        raise BookingError("This person is on approved leave that day.")
    first, last = span(day, start, end)
    for other in employee.shifts.filter(date__gte=day - timedelta(days=1), date__lte=day + timedelta(days=1)):
        other_first, other_last = span(other.date, other.start_time, other.end_time)
        if first < other_last and other_first < last:
            raise BookingError("This overlaps another shift for the same person.")
    shift = RosterShift.objects.create(tenant=employee.tenant, employee=employee, date=day, start_time=start,
                                       end_time=end, note=note, created_by=actor)
    notify_user(employee.user, "shift_added", "You have a new shift", f"{day} {start:%H:%M} to {end:%H:%M}")
    log_action("rota.shift_added", request=request, user=actor, resource=shift)
    return shift


@transaction.atomic
def remove_shift(shift, *, actor, today, request=None):
    if shift.date < today:
        raise BookingError("Past shifts are kept as a record and cannot be removed.")
    notify_user(shift.employee.user, "shift_removed", "A shift was removed",
                f"{shift.date} {shift.start_time:%H:%M} to {shift.end_time:%H:%M}")
    log_action("rota.shift_removed", request=request, user=actor, resource=shift,
               previous={"date": str(shift.date), "employee": str(shift.employee_id)})
    shift.delete()


def leave_days(employee, kind, year, statuses):
    leaves = employee.leave_requests.filter(kind=kind, status__in=statuses, start_date__lte=date(year, 12, 31),
                                            end_date__gte=date(year, 1, 1))
    return sum(1 for leave in leaves for d in counted_dates(leave) if d.year == year)


def entitlement(tenant, kind):
    key = ENTITLEMENTS.get(kind)
    return int(tenant.settings.get(key, 0) or 0) if key else 0


def leave_balance(employee, year):
    rows = []
    for kind in ENTITLEMENTS:
        allowed = entitlement(employee.tenant, kind)
        used = leave_days(employee, kind, year, ["approved"])
        pending = leave_days(employee, kind, year, ["pending"])
        rows.append({"kind": kind, "year": year, "entitlement": allowed or None, "used": used, "pending": pending,
                     "remaining": allowed - used - pending if allowed else None})
    return rows


def check_entitlement(employee, kind, start, end, statuses):
    """Refuse leave that would take a limited kind past its yearly entitlement."""
    allowed = entitlement(employee.tenant, kind)
    if not allowed:
        return
    asked = working_dates(employee, start, end)
    for year in range(start.year, end.year + 1):
        left = allowed - leave_days(employee, kind, year, statuses)
        if sum(d.year == year for d in asked) > left:
            raise BookingError(f"Only {max(left, 0)} day(s) of {kind} leave remain in {year}.")
