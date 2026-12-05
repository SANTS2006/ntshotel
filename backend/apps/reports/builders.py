"""Report definitions. Every figure comes from stored records; nothing is estimated or hard-coded.

Each builder takes a Ctx and returns (columns, rows, summary). Querysets MUST go through ctx.qs(), which applies the
hotel and branch restriction.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Count, Q, Sum

from apps.cashiering.models import CashMovement, SalePayment
from apps.events.models import EventBooking
from apps.frontdesk.models import Folio, FolioLine
from apps.guestcare.models import Complaint
from apps.hr import rota
from apps.hr.models import Attendance, Employee, LeaveRequest, PerformanceReview, RosterShift
from apps.inventory.models import InventoryItem, PurchaseOrder, StockMovement, SupplierPayment
from apps.operations.models import HousekeepingTask, MaintenanceTicket, ServiceRequest
from apps.payments.invoice import net_credit, revenue_effect
from apps.payments.models import BookingRefund, Invoice, Payment
from apps.payroll.models import Payslip
from apps.reservations.models import Reservation, ReservationRoom
from apps.rooms.models import Bed, Room

from .models import Expense, FixedAsset

ZERO = Decimal("0.00")
SOLD = ("confirmed", "partially_paid", "checked_in", "checked_out")


@dataclass
class Ctx:
    tenant: object
    branch_id: object  # None = all branches
    start: date
    end: date  # inclusive
    group: str
    payroll_visible: bool

    @property
    def tz(self):
        return ZoneInfo(self.tenant.timezone or "UTC")

    def qs(self, model, branch_field="branch_id"):
        qs = model.objects.filter(tenant=self.tenant)
        return qs.filter(**{branch_field: self.branch_id}) if self.branch_id else qs

    def window(self, field="created_at"):
        """Filter kwargs for a datetime field, using the hotel's own calendar days."""
        return {f"{field}__gte": datetime.combine(self.start, time.min, self.tz),
                f"{field}__lt": datetime.combine(self.end + timedelta(days=1), time.min, self.tz)}

    def bucket(self, value):
        d = value.astimezone(self.tz).date() if isinstance(value, datetime) else value
        if self.group == "week":
            return f"{d.isocalendar().year}-W{d.isocalendar().week:02d}"
        return d.strftime({"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}[self.group])


def _sum(qs, field):
    return (qs.aggregate(s=Sum(field))["s"] or ZERO).quantize(ZERO)


def _pct(part, whole):
    return round(100 * part / whole, 1) if whole else 0


def bookings(ctx):
    rows = defaultdict(Counter)
    value = defaultdict(lambda: ZERO)
    sources, nights, online, converted = Counter(), [], 0, 0
    for r in ctx.qs(Reservation).filter(**ctx.window()):
        key = ctx.bucket(r.created_at)
        rows[key]["total"] += 1
        rows[key][r.status] += 1
        sources[r.source] += 1
        if r.source == "online":
            online += 1
            converted += r.status in SOLD
        if r.status in SOLD:
            value[key] += r.total
            nights.append(r.nights)
    table = [[k, c["total"], sum(c[s] for s in SOLD), c["cancelled"], c["no_show"], c["expired"], value[k]]
             for k, c in sorted(rows.items())]
    return (["Period", "Bookings", "Confirmed or stayed", "Cancelled", "No-show", "Expired", "Booked value"], table, {
        "bookings": sum(r[1] for r in table),
        "average_length_of_stay": round(sum(nights) / len(nights), 2) if nights else 0,
        "online_conversion_percent": _pct(converted, online),
        **{f"source_{k}": v for k, v in sorted(sources.items())}})


def _allocations(ctx):
    return ctx.qs(ReservationRoom).filter(reservation__status__in=SOLD, check_in__lte=ctx.end, check_out__gt=ctx.start) \
        .select_related("room__category", "bed")


def _nights_within(ctx, alloc):
    return (min(alloc.check_out, ctx.end + timedelta(days=1)) - max(alloc.check_in, ctx.start)).days


def _units(ctx):
    """Sellable units today: private rooms plus beds in shared rooms. Past changes to inventory are not tracked."""
    private = ctx.qs(Room).filter(is_active=True, category__is_shared=False).count()
    beds = ctx.qs(Bed, "room__branch_id").filter(is_active=True, room__is_active=True, room__category__is_shared=True).count()
    return private, beds


def occupancy(ctx):
    private, beds = _units(ctx)
    allocs = list(_allocations(ctx))
    table, sold_total, revenue_total, bed_total = [], 0, ZERO, 0
    day = ctx.start
    while day <= ctx.end:
        tonight = [a for a in allocs if a.check_in <= day < a.check_out]
        revenue = sum((a.rate_on(day) for a in tonight), ZERO)
        beds_sold = sum(1 for a in tonight if a.bed_id)
        sold, units = len(tonight), private + beds
        table.append([day.isoformat(), units, sold, max(units - sold, 0), _pct(sold, units), beds_sold, revenue,
                      round(revenue / sold, 2) if sold else ZERO, round(revenue / units, 2) if units else ZERO])
        sold_total, revenue_total, bed_total = sold_total + sold, revenue_total + revenue, bed_total + beds_sold
        day += timedelta(days=1)
    days = len(table)
    return (["Date", "Units", "Sold", "Free", "Occupancy %", "Beds sold", "Room revenue", "ADR", "RevPAR"], table, {
        "occupancy_percent": _pct(sold_total, (private + beds) * days),
        "bed_occupancy_percent": _pct(bed_total, beds * days),
        "room_revenue_booked": revenue_total,
        "adr": round(revenue_total / sold_total, 2) if sold_total else ZERO,
        "revpar": round(revenue_total / ((private + beds) * days), 2) if private + beds else ZERO})


def room_performance(ctx):
    rooms, categories = defaultdict(lambda: [0, ZERO]), defaultdict(lambda: [0, ZERO])
    names = {}
    for a in _allocations(ctx):
        n = _nights_within(ctx, a)
        names[a.room_id] = (a.room.number, a.room.category.name)
        for bucket, key in ((rooms, a.room_id), (categories, a.room.category.name)):
            bucket[key][0] += n
            first = max(a.check_in, ctx.start)
            bucket[key][1] += sum(a.rates_between(first, first + timedelta(days=n)).values(), ZERO)
    table = sorted(([*names[k], v[0], v[1]] for k, v in rooms.items()), key=lambda r: -r[3])
    return (["Room", "Category", "Nights sold", "Room revenue"], table,
            {f"category_{k}": v[1] for k, v in sorted(categories.items())})


def financial(ctx):
    table = []
    charges = defaultdict(lambda: ZERO)
    for line in ctx.qs(FolioLine).filter(**ctx.window()).select_related("reverses"):
        kind = line.reverses.kind if line.kind == "reversal" else line.kind
        if kind not in ("payment", "refund"):
            charges[kind] += line.amount
    table += [["Folio charges", k.replace("_", " "), v] for k, v in sorted(charges.items())]
    noted, noted_tax = _note_effects(ctx)
    if noted:
        table.append(["Folio charges", "credit and debit notes", noted])

    received = defaultdict(lambda: ZERO)
    for p in ctx.qs(Payment).filter(status="completed", **ctx.window("completed_at")):
        received[p.method] += p.amount
    refunds = ZERO
    for s in ctx.qs(SalePayment).filter(**ctx.window()):
        if s.entry == "refund":
            refunds += s.amount
        else:
            received[s.method] += s.amount if s.entry == "payment" else -s.amount
    booking_refunds = (_sum(ctx.qs(BookingRefund).filter(**ctx.window()), "amount")
                       + _sum(ctx.qs(CashMovement).filter(kind="refund", **ctx.window()), "amount"))
    table += [["Money received", k.replace("_", " "), v] for k, v in sorted(received.items())]

    expenses = {"Cash-drawer expenses": _sum(ctx.qs(CashMovement).filter(kind="expense", **ctx.window()), "amount"),
                "Supplier payments": _sum(ctx.qs(SupplierPayment).filter(**ctx.window()), "amount")}
    if ctx.payroll_visible and not ctx.branch_id:
        expenses["Salaries paid"] = _sum(Payslip.objects.filter(tenant=ctx.tenant, **ctx.window("paid_at")), "net")
    table += [["Money paid out", k, v] for k, v in expenses.items()]
    table += [["Refunds", "restaurant and events", refunds], ["Refunds", "room bookings", booking_refunds]]

    open_folios = ctx.qs(FolioLine).filter(folio__status=Folio.Status.OPEN)
    total_in, total_out = sum(received.values(), ZERO), sum(expenses.values(), ZERO) + refunds + booking_refunds
    return (["Section", "Item", f"Amount ({ctx.tenant.currency})"], table, {
        "charges_posted": sum(charges.values(), ZERO) + noted, "taxes": charges.get("tax", ZERO) + noted_tax,
        "money_received": total_in, "money_paid_out_including_refunds": total_out,
        "net_cash_movement": total_in - total_out,
        "open_folio_balance_now": _sum(open_folios, "amount"),
        "note": "Cash-basis summary; see the profit and loss report for profit."
                + ("" if ctx.payroll_visible and not ctx.branch_id else " Salaries are not included.")})


def _note_effects(ctx):
    """(effect on charges incl. tax, effect on tax) of credit notes, debit notes and replacement invoices issued in
    the period, per booking. Notes on cancelled bookings change the fee instead and are handled with it."""
    firsts = {}
    for reservation_id, pk in Invoice.objects.filter(tenant=ctx.tenant, kind=Invoice.Kind.INVOICE) \
            .order_by("-sequence").values_list("reservation_id", "pk"):
        firsts[reservation_id] = pk  # the lowest sequence is written last
    total = tax = ZERO
    for d in ctx.qs(Invoice).filter(**ctx.window()).exclude(reservation__status__in=("cancelled", "no_show", "refunded")):
        sign = revenue_effect(d, firsts.get(d.reservation_id))
        total += sign * d.total
        tax += sign * d.tax_amount
    return total, tax


REVENUE_LABELS = {"room_charge": "Rooms", "extra_night": "Rooms", "discount": "Discounts given",
                  "package": "Packages", "service": "Services", "restaurant": "Restaurant (charged to rooms)",
                  "minibar": "Minibar", "late_checkout": "Late check-out fees", "adjustment": "Folio adjustments"}


def profit_and_loss(ctx):
    """Accrual view: income when it is charged or earned, costs when they are incurred. Tax collected is not income."""
    revenue = defaultdict(lambda: ZERO)
    tax = ZERO
    for line in ctx.qs(FolioLine).filter(**ctx.window()).select_related("reverses"):
        kind = line.reverses.kind if line.kind == "reversal" else line.kind
        if kind == "tax":
            tax += line.amount
        elif kind in REVENUE_LABELS:
            revenue[REVENUE_LABELS[kind]] += line.amount

    for s in ctx.qs(SalePayment).filter(order__isnull=False, **ctx.window()):
        revenue["Restaurant (direct sales)"] += s.amount if s.entry == "payment" else -s.amount
    events = _sum(ctx.qs(EventBooking).filter(status__in=("confirmed", "completed"), start_date__gte=ctx.start,
                                              start_date__lte=ctx.end), "amount")
    if events:
        revenue["Events"] = events
    noted, noted_tax = _note_effects(ctx)
    if noted:
        revenue["Credit and debit notes"] += noted - noted_tax
        tax += noted_tax
    released = ctx.qs(Reservation).filter(status__in=("cancelled", "no_show", "refunded"), cancellation_fee__gt=0,
                                          **ctx.window("cancelled_at"))
    kept = sum((max(min(r.cancellation_fee - net_credit(r), r.amount_paid), ZERO) for r in released), ZERO)
    if kept:
        revenue["Cancellation and no-show fees"] = kept

    costs = defaultdict(lambda: ZERO)
    unvalued = 0
    for m in ctx.qs(StockMovement).filter(**ctx.window()).exclude(kind="received"):
        if m.unit_cost:
            costs["Stock used, damaged or expired"] += (-m.change * m.unit_cost).quantize(ZERO)
        elif m.change < 0:
            unvalued += 1
    month_ends = []  # months that end inside the period
    day = ctx.start.replace(day=1)
    while day <= ctx.end:
        following = (day + timedelta(days=32)).replace(day=1)
        if following - timedelta(days=1) <= ctx.end:
            month_ends.append(following - timedelta(days=1))
        day = following
    for asset in ctx.qs(FixedAsset).filter(acquired_on__lte=ctx.end):
        charge = sum((asset.charge_for(m) for m in month_ends), ZERO)
        if charge:
            costs["Depreciation"] += charge
        if asset.disposed_on and ctx.start <= asset.disposed_on <= ctx.end:
            loss = asset.book_value - (asset.disposal_proceeds or ZERO)
            if loss:
                costs["Loss (gain) on disposal of assets"] += loss
    include_payroll = ctx.payroll_visible
    if include_payroll:
        months = Q(pk__in=[])
        for month_end in month_ends:  # a month counts once, with its last day
            months |= Q(period__year=month_end.year, period__month=month_end.month)
        slips = Payslip.objects.filter(months, tenant=ctx.tenant, period__status__in=("approved", "paid"))
        if ctx.branch_id:
            slips = slips.filter(employee__user__branch_id=ctx.branch_id)
        totals = slips.aggregate(b=Sum("basic"), e=Sum("earnings"))
        costs["Salaries and allowances (gross)"] += ((totals["b"] or ZERO) + (totals["e"] or ZERO)).quantize(ZERO)
    costs["Maintenance"] += _sum(ctx.qs(MaintenanceTicket).filter(status="completed", **ctx.window("completed_at")), "cost")
    costs["Cash-drawer expenses"] += _sum(ctx.qs(CashMovement).filter(kind="expense", **ctx.window()), "amount")
    for e in ctx.qs(Expense).filter(voided_at__isnull=True, incurred_on__gte=ctx.start, incurred_on__lte=ctx.end):
        costs[e.category.replace("_", " ").capitalize()] += e.amount

    table = [["Income", k, v] for k, v in sorted(revenue.items()) if v]
    table += [["Costs", k, v] for k, v in sorted(costs.items()) if v]
    income, spent = sum(revenue.values(), ZERO), sum(costs.values(), ZERO)
    notes = ["Management figures from operating records; not audited accounts.",
             "Salaries are counted for months that end inside the period."
             if include_payroll else "Salaries are NOT included (no payroll access), so profit is overstated.",
             "Do not enter the same cost both as a cash-drawer expense and as an expense record."]
    if ctx.branch_id:
        notes.append("Branch view: hotel-wide expenses and hotel-level staff are excluded.")
    if unvalued:
        notes.append(f"{unvalued} stock movement(s) had no purchase cost and are counted as zero.")
    summary = {"total_income": income, "total_costs": spent, "net_profit": income - spent,
               "margin_percent": _pct(income - spent, income) if income > 0 else 0, "tax_collected_not_income": tax}
    tax_rate = Decimal(str(ctx.tenant.settings.get("income_tax_rate_percent", 0)))
    if tax_rate and not ctx.branch_id:  # income tax is a charge on the whole business, not a branch
        estimate = (max(income - spent, ZERO) * tax_rate / 100).quantize(ZERO)
        summary["estimated_income_tax"] = estimate
        summary["profit_after_estimated_tax"] = income - spent - estimate
        notes.append(f"Income tax is a rough estimate at {tax_rate}% of this period's profit; it ignores allowances, "
                     "carried-forward losses and minimum tax. Confirm with an accountant.")
    else:
        notes.append("Income tax is not included.")
    return ["Section", "Item", f"Amount ({ctx.tenant.currency})"], table, {**summary, "note": " ".join(notes)}


def staff_attendance(ctx):
    qs = Attendance.objects.filter(tenant=ctx.tenant, **ctx.window("clock_in")).select_related("employee__user")
    if ctx.branch_id:
        qs = qs.filter(employee__user__branch_id=ctx.branch_id)
    people = defaultdict(lambda: [0, 0.0, 0])
    for a in qs:
        row = people[(a.employee.employee_number, a.employee.user.full_name)]
        row[0] += 1
        if a.clock_out:
            row[1] += (a.clock_out - a.clock_in).total_seconds() / 3600
        else:
            row[2] += 1
    table = [[n, name, v[0], round(v[1], 2), v[2]] for (n, name), v in sorted(people.items())]
    return ["Number", "Name", "Clock-ins", "Hours", "Not clocked out"], table, {"hours": round(sum(r[3] for r in table), 2)}


def payroll(ctx):
    months = Q()
    day = ctx.start.replace(day=1)
    while day <= ctx.end:
        months |= Q(period__year=day.year, period__month=day.month)
        day = (day + timedelta(days=32)).replace(day=1)
    slips = Payslip.objects.filter(months, tenant=ctx.tenant).select_related("employee__user", "period") \
        .order_by("period__year", "period__month", "employee__employee_number")
    table = [[f"{s.period.year}-{s.period.month:02d}", s.employee.employee_number, s.employee.user.full_name, s.basic,
              s.earnings, s.deductions, s.net, s.period.status, "yes" if s.paid_at else "no"] for s in slips]
    return (["Month", "Number", "Name", "Basic", "Earnings", "Deductions", "Net", "Payroll status", "Paid"], table, {
        "net_total": sum((r[6] for r in table), ZERO), "paid_total": sum((r[6] for r in table if r[8] == "yes"), ZERO)})


def _by_status(ctx, model, group_field, heading):
    counts = ctx.qs(model).filter(**ctx.window()).values(group_field, "status").annotate(n=Count("id")) \
        .order_by(group_field, "status")
    table = [[r[group_field], r["status"], r["n"]] for r in counts]
    return [heading, "Status", "Count"], table, {"total": sum(r[2] for r in table)}


def housekeeping(ctx):
    return _by_status(ctx, HousekeepingTask, "priority", "Priority")


def maintenance(ctx):
    columns, table, summary = _by_status(ctx, MaintenanceTicket, "category", "Category")
    summary["cost"] = _sum(ctx.qs(MaintenanceTicket).filter(**ctx.window()), "cost")
    return columns, table, summary


def complaints(ctx):
    return _by_status(ctx, Complaint, "category", "Category")


def service_requests(ctx):
    return _by_status(ctx, ServiceRequest, "kind", "Kind")


def inventory(ctx):
    items = list(ctx.qs(InventoryItem).filter(is_active=True).order_by("category", "name"))
    table = [[i.category, i.name, i.unit, i.quantity, i.min_level, "yes" if i.quantity <= i.min_level else "no"] for i in items]
    return (["Category", "Item", "Unit", "In stock", "Minimum", "Low"], table,
            {"items": len(table), "low_stock": sum(1 for r in table if r[5] == "yes")})


def purchases(ctx):
    orders = ctx.qs(PurchaseOrder).filter(**ctx.window()).select_related("supplier") \
        .prefetch_related("lines", "payments").order_by("created_at")
    table = [[o.created_at.astimezone(ctx.tz).date().isoformat(), o.supplier.name, o.status, o.invoice_number,
              o.total, o.received_value, o.paid, o.outstanding] for o in orders]
    return (["Date", "Supplier", "Status", "Invoice", "Ordered", "Received", "Paid", "Outstanding"], table, {
        "ordered": sum((r[4] for r in table), ZERO), "outstanding": sum((r[7] for r in table), ZERO)})


def stock_movements(ctx):
    """What each item started with, what moved, and what it ended with."""
    items = list(ctx.qs(InventoryItem).order_by("category", "name"))
    moves = ctx.qs(StockMovement)
    start, stop = ctx.window()["created_at__gte"], ctx.window()["created_at__lt"]
    opening = {}
    for item_id, change in moves.filter(created_at__lt=start).values_list("item_id", "change"):
        opening[item_id] = opening.get(item_id, ZERO) + change
    totals = defaultdict(lambda: defaultdict(lambda: ZERO))
    used_value = defaultdict(lambda: ZERO)
    for m in moves.filter(created_at__gte=start, created_at__lt=stop):
        totals[m.item_id][m.kind] += m.change
        if m.kind in ("issued", "damaged", "expired"):
            used_value[m.item_id] += -m.change * m.unit_cost
    table = []
    for i in items:
        t, first = totals[i.pk], opening.get(i.pk, ZERO)
        if not (first or any(t.values())):
            continue
        table.append([i.category, i.name, i.unit, first, t["received"], -t["issued"], -t["damaged"], -t["expired"],
                      t["adjustment"], first + sum(t.values(), ZERO), used_value[i.pk].quantize(ZERO)])
    return (["Category", "Item", "Unit", "Opening", "Received", "Issued", "Damaged", "Expired", "Adjusted", "Closing",
             f"Value used ({ctx.tenant.currency})"], table, {
        "value_used": sum((r[10] for r in table), ZERO),
        "note": "Value is at average purchase cost; stock bought before costs were recorded counts as zero."})


def _work_by_person(ctx):
    """Per employee: planned and attended hours, leave days in the period, and jobs finished."""
    employees = Employee.objects.filter(tenant=ctx.tenant).select_related("user", "department")
    if ctx.branch_id:
        employees = employees.filter(user__branch_id=ctx.branch_id)
    people = {e.user_id: {"employee": e, "planned": 0.0, "attended": 0.0, "leave": 0, "rooms": 0, "repairs": 0}
              for e in employees}
    by_employee = {p["employee"].pk: p for p in people.values()}
    for shift in RosterShift.objects.filter(tenant=ctx.tenant, date__gte=ctx.start, date__lte=ctx.end):
        if shift.employee_id in by_employee:
            by_employee[shift.employee_id]["planned"] += rota.hours(shift)
    for a in Attendance.objects.filter(tenant=ctx.tenant, clock_out__isnull=False, **ctx.window("clock_in")):
        if a.employee_id in by_employee:
            by_employee[a.employee_id]["attended"] += (a.clock_out - a.clock_in).total_seconds() / 3600
    for leave in LeaveRequest.objects.filter(tenant=ctx.tenant, status="approved", start_date__lte=ctx.end,
                                             end_date__gte=ctx.start):
        if leave.employee_id in by_employee:
            by_employee[leave.employee_id]["leave"] += sum(ctx.start <= d <= ctx.end for d in rota.counted_dates(leave))
    for model, done, key in ((HousekeepingTask, "cleaned_at", "rooms"), (MaintenanceTicket, "completed_at", "repairs")):
        for user_id in ctx.qs(model).filter(**ctx.window(done)).values_list("assigned_to_id", flat=True):
            if user_id in people:
                people[user_id][key] += 1
    return list(people.values())


def staff_performance(ctx):
    latest = {}  # the most recent manager review touching the period, per employee
    for review in PerformanceReview.objects.filter(tenant=ctx.tenant, period_start__lte=ctx.end,
                                                   period_end__gte=ctx.start).order_by("period_end"):
        latest[review.employee_id] = review.overall
    table = [[p["employee"].employee_number, p["employee"].user.full_name,
              p["employee"].department.name if p["employee"].department else "", round(p["planned"], 2),
              round(p["attended"], 2), p["leave"], p["rooms"], p["repairs"], latest.get(p["employee"].pk, "")]
             for p in sorted(_work_by_person(ctx), key=lambda p: p["employee"].employee_number)]
    return (["Number", "Name", "Department", "Rostered hours", "Clocked hours", "Leave days", "Rooms cleaned",
             "Repairs closed", "Review rating (1-5)"], table, {
        "rostered_hours": round(sum(r[3] for r in table), 2), "clocked_hours": round(sum(r[4] for r in table), 2),
        "note": "The rating is the latest manager review in the period. The other columns are counts of recorded activity, "
                "not a score; jobs are credited to the person they were assigned to."})


def department_activity(ctx):
    departments = defaultdict(lambda: [0, 0.0, 0.0, 0, 0, 0])
    for p in _work_by_person(ctx):
        e = p["employee"]
        row = departments[e.department.name if e.department else "No department"]
        for index, value in enumerate((1, p["planned"], p["attended"], p["leave"], p["rooms"], p["repairs"])):
            row[index] += value
    table = [[name, v[0], round(v[1], 2), round(v[2], 2), v[3], v[4], v[5]] for name, v in sorted(departments.items())]
    return (["Department", "Staff", "Rostered hours", "Clocked hours", "Leave days", "Rooms cleaned", "Repairs closed"],
            table, {"staff": sum(r[1] for r in table)})


ALL = ("reports.view_all", "reports.view_branch")
# slug: (builder, title, permission codenames of which one is needed)
REPORTS = {
    "bookings": (bookings, "Bookings", ALL),
    "occupancy": (occupancy, "Occupancy, ADR and RevPAR", ALL),
    "room-performance": (room_performance, "Room performance", ALL),
    "financial": (financial, "Financial summary", ALL + ("accounting.view",)),
    "profit-and-loss": (profit_and_loss, "Profit and loss", ("reports.view_all", "accounting.view")),
    "attendance": (staff_attendance, "Staff attendance", ("reports.view_all", "staff.manage")),
    "payroll": (payroll, "Payroll and salary payments", ("payroll.view_all",)),
    "housekeeping": (housekeeping, "Housekeeping", ALL + ("housekeeping.manage",)),
    "maintenance": (maintenance, "Maintenance", ALL + ("maintenance.manage",)),
    "inventory": (inventory, "Current stock", ALL + ("inventory.manage",)),
    "stock-movements": (stock_movements, "Stock movements", ALL + ("inventory.manage", "accounting.view")),
    "staff-performance": (staff_performance, "Staff performance", ("reports.view_all", "staff.manage")),
    "department-activity": (department_activity, "Department activity", ("reports.view_all", "staff.manage")),
    "purchases": (purchases, "Supplier purchases", ALL + ("inventory.manage", "accounting.view")),
    "complaints": (complaints, "Guest complaints", ALL),
    "service-requests": (service_requests, "Service requests", ALL),
}
