"""Role-based dashboard figures. Each block is included only if the user's role may see it; all values are queried live."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.backups.models import BackupRecord
from apps.cashiering.models import CashierShift, SalePayment
from apps.core.scoping import scope_queryset
from apps.frontdesk.models import FolioLine
from apps.guestcare.models import Complaint, Notification
from apps.hr.models import LeaveRequest
from apps.inventory.models import InventoryItem, PurchaseOrder
from apps.marketing.models import Review
from apps.operations.models import HousekeepingTask, MaintenanceTicket, ServiceRequest
from apps.payments.models import BookingRefund, Payment
from apps.payroll.models import PayrollPeriod
from apps.reservations.models import Reservation, ReservationRoom
from apps.restaurant.models import Order
from apps.rooms.models import Bed, Room
from apps.tenants.models import Tenant

from .builders import SOLD, ZERO

TREND_DAYS = 14
UPCOMING = ("confirmed", "partially_paid")


def _booking_row(r):
    return {"id": str(r.id), "reference": r.reference, "guest": r.guest.full_name, "status": r.status,
            "check_in": r.check_in.isoformat(), "check_out": r.check_out.isoformat()}


def staff_dashboard(user):
    tenant = user.tenant
    tz = ZoneInfo(tenant.timezone or "UTC")
    today = timezone.now().astimezone(tz).date()
    days = [today - timedelta(days=n) for n in range(TREND_DAYS - 1, -1, -1)]
    since = datetime.combine(days[0], time.min, tz)
    midnight = datetime.combine(today, time.min, tz)
    can = user.has_role_permission

    def scoped(model):
        return scope_queryset(model.objects.all(), user)

    def by_day(rows):
        totals = dict.fromkeys(days, 0)
        for moment, value in rows:
            day = moment.astimezone(tz).date()
            if day in totals:
                totals[day] += value
        return [{"date": d.isoformat(), "value": str(v)} for d, v in totals.items()]

    data = {"kind": "staff", "date": today.isoformat(), "currency": tenant.currency, "cards": [], "lists": {},
            "trends": {}}

    def card(key, label, value, link=None):
        data["cards"].append({"key": key, "label": label, "value": str(value), "link": link})

    if can("reservations.view"):
        bookings = scoped(Reservation).select_related("guest")
        arrivals = bookings.filter(check_in=today, status__in=UPCOMING).order_by("reference")
        departures = bookings.filter(check_out__lte=today, status="checked_in").order_by("check_out")
        card("arrivals", "Arrivals today", arrivals.count(), "reservations")
        card("departures", "Departures due", departures.count(), "reservations")
        card("in_house", "Guests in house", bookings.filter(status="checked_in").count(), "reservations")
        card("unconfirmed", "Awaiting payment", bookings.filter(status__in=("pending", "awaiting_payment")).count(),
             "reservations")
        data["lists"]["arrivals"] = [_booking_row(r) for r in arrivals[:10]]
        data["lists"]["departures"] = [_booking_row(r) for r in departures[:10]]
        data["trends"]["bookings"] = by_day(
            (created, 1) for created in bookings.filter(created_at__gte=since).values_list("created_at", flat=True))
        card("complaints", "Open complaints", scoped(Complaint).exclude(status="resolved").count(), "complaints")
        card("service_requests", "Open service requests",
             scoped(ServiceRequest).exclude(status__in=("completed", "cancelled")).count(), "service-requests")

    if can("rooms.view"):
        rooms = scoped(Room).filter(is_active=True)
        data["room_status"] = {r["status"]: r["n"] for r in rooms.values("status").annotate(n=Count("id"))}
        private = rooms.filter(category__is_shared=False).count()
        beds = Bed.objects.filter(room__in=rooms.filter(category__is_shared=True), is_active=True).count()
        sold = scoped(ReservationRoom) if not user.branch_id else ReservationRoom.objects.filter(
            tenant=tenant, reservation__branch_id=user.branch_id)
        sold = sold.filter(reservation__status__in=SOLD, check_in__lte=today, check_out__gt=today).count()
        units = private + beds
        card("occupancy", "Occupancy tonight", f"{round(100 * sold / units, 1) if units else 0}%", "rooms")

    if can("payments.view_all") or can("accounting.view"):
        money = [(p.completed_at, p.amount) for p in scoped(Payment).filter(status="completed", completed_at__gte=since)]
        money += [(s.created_at, s.amount if s.entry == "payment" else -s.amount)
                  for s in scoped(SalePayment).filter(created_at__gte=since)]
        money += [(r.created_at, -r.amount) for r in scoped(BookingRefund).filter(created_at__gte=since)]
        data["trends"]["money_received"] = by_day(money)
        card("received_today", "Received today (net)", sum((v for m, v in money if m >= midnight), ZERO), "reports")
        owed = scoped(FolioLine).filter(folio__status="open").aggregate(s=Sum("amount"))["s"] or ZERO
        card("outstanding", "Open folio balances", owed.quantize(ZERO), "reservations")
        card("review_payments", "Payments needing review", scoped(Payment).filter(needs_review=True).count(), "payments")

    if can("housekeeping.manage") or can("housekeeping.work"):
        tasks = scoped(HousekeepingTask).filter(status__in=HousekeepingTask.OPEN)
        if not can("housekeeping.manage"):
            tasks = tasks.filter(assigned_to=user)
        card("housekeeping", "Open cleaning tasks", tasks.count(), "housekeeping")
    if can("maintenance.manage") or can("maintenance.work"):
        tickets = scoped(MaintenanceTicket).filter(status__in=MaintenanceTicket.OPEN)
        if not can("maintenance.manage"):
            tickets = tickets.filter(assigned_to=user)
        card("maintenance", "Open maintenance", tickets.count(), "maintenance")
        card("maintenance_urgent", "Urgent maintenance", tickets.filter(priority="urgent").count(), "maintenance")
    if can("restaurant.manage") or can("orders.manage"):
        card("orders", "Orders in progress", scoped(Order).filter(status__in=("placed", "preparing", "ready")).count(),
             "orders")
    if can("inventory.manage"):
        low = scoped(InventoryItem).filter(is_active=True, quantity__lte=F("min_level")).count()
        card("low_stock", "Low-stock items", low, "inventory")
        card("purchases_pending", "Purchases to approve", scoped(PurchaseOrder).filter(status="requested").count(),
             "purchases")
    if can("staff.manage"):
        leave = LeaveRequest.objects.filter(tenant=tenant, status="pending")
        if user.branch_id:
            leave = leave.filter(employee__user__branch_id=user.branch_id)
        card("leave_pending", "Leave requests", leave.count(), "leave")
    if can("payments.view_all"):
        card("shifts_pending", "Shifts to approve", scoped(CashierShift).filter(status="closed").count(), "shifts")
    if can("payroll.manage") and not user.branch_id:
        card("payroll_pending", "Payroll to approve",
             PayrollPeriod.objects.filter(tenant=tenant, status="submitted").count(), "payroll")
    if can("website.manage"):
        card("reviews_pending", "Reviews to moderate", scoped(Review).filter(status="pending").count(), "reviews")
    return data


def platform_dashboard():
    hotels = {r["status"]: r["n"] for r in Tenant.objects.values("status").annotate(n=Count("id"))}
    last = BackupRecord.objects.filter(status="completed").order_by("-completed_at").first()
    month_ago = timezone.now() - timedelta(days=30)
    cards = [("hotels", "Hotels", sum(hotels.values())), ("active", "Active", hotels.get("active", 0)),
             ("suspended", "Suspended", hotels.get("suspended", 0)),
             ("new_hotels", "New in 30 days", Tenant.objects.filter(created_at__gte=month_ago).count()),
             ("staff", "Staff accounts", User.objects.filter(tenant__isnull=False, is_customer=False).count()),
             ("customers", "Customer accounts", User.objects.filter(is_customer=True).count()),
             ("failed_backups", "Failed backups (30 days)",
              BackupRecord.objects.filter(status="failed", created_at__gte=month_ago).count()),
             ("last_backup", "Last good backup", last.completed_at.date().isoformat() if last and last.completed_at else "never")]
    return {"kind": "platform", "cards": [{"key": k, "label": label, "value": str(v), "link": None}
                                          for k, label, v in cards]}


def customer_dashboard(user):
    bookings = Reservation.objects.filter(tenant=user.tenant, guest__user=user)
    upcoming = bookings.filter(Q(status="checked_in") | Q(status__in=("pending", "awaiting_payment", *UPCOMING),
                                                          check_out__gte=timezone.localdate())) \
        .select_related("guest").order_by("check_in")
    return {"kind": "customer", "currency": user.tenant.currency,
            "cards": [{"key": "upcoming", "label": "Current and upcoming stays", "value": str(upcoming.count()), "link": None},
                      {"key": "unread", "label": "Unread notifications",
                       "value": str(Notification.objects.filter(user=user, read_at__isnull=True).count()), "link": None}],
            "lists": {"upcoming": [_booking_row(r) for r in upcoming[:10]]}}
