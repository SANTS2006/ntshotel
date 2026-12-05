"""Check-in / check-out, stay changes and guest folios. Every mutation is atomic and locks the reservation + rooms."""
import uuid
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.marketing import pricing
from apps.reservations import emails as booking_emails
from apps.reservations import services as rs
from apps.reservations.models import BookingActivity, Reservation
from apps.rooms.models import Room, RoomBlock

from .models import Folio, FolioLine

BookingError, AvailabilityConflict = rs.BookingError, rs.AvailabilityConflict
READY = (Room.Status.AVAILABLE, Room.Status.RESERVED)
CHARGE_KINDS = {FolioLine.Kind.SERVICE, FolioLine.Kind.RESTAURANT, FolioLine.Kind.MINIBAR,
                FolioLine.Kind.LATE_CHECKOUT, FolioLine.Kind.ADJUSTMENT}


def _q(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def tenant_now(tenant):
    return timezone.now().astimezone(ZoneInfo(tenant.timezone or "UTC"))


def post_line(folio, kind, description, amount, *, user=None, **kw):
    if folio.status != Folio.Status.OPEN:
        raise BookingError("Folio is closed.")
    amount = _q(amount)
    if amount == 0:
        raise BookingError("Amount cannot be zero.")
    return FolioLine.objects.create(tenant=folio.tenant, branch=folio.branch, folio=folio, kind=kind,
                                    description=description[:200], amount=amount, created_by=user, **kw)


def _request_cleaning(room, instructions):
    from apps.operations.services import ensure_task  # local import: operations depends on frontdesk
    ensure_task(room, instructions=instructions)


def _activity(res, action, user, frm="", to="", note=""):
    BookingActivity.objects.create(tenant=res.tenant, reservation=res, action=action, user=user,
                                   from_status=frm, to_status=to, note=note[:300])


def _lock_reservation(res):
    return Reservation.objects.select_for_update().select_related("tenant", "branch").get(pk=res.pk)


def _lock_rooms(room_ids):
    return {r.pk: r for r in Room.objects.select_for_update().filter(pk__in=room_ids).order_by("pk")}


def _room_conflict(room, ci, co, exclude_reservation):
    live = rs._live_allocations(ci, co, timezone.now()).exclude(reservation=exclude_reservation)
    if live.filter(room=room).exists():
        return True
    return RoomBlock.objects.filter(room=room, start_date__lt=co, end_date__gte=ci).exists()


def _move_allocation(res, alloc, new_room_id, *, require_ready):
    if alloc.bed_id:
        raise BookingError("Bed allocations cannot be moved this way.")
    try:
        new_room_id = uuid.UUID(str(new_room_id))
    except ValueError:
        raise BookingError("Invalid room.")
    new = _lock_rooms([new_room_id]).get(new_room_id)
    if new is None or new.tenant_id != res.tenant_id or new.branch_id != res.branch_id or not new.is_active:
        raise BookingError("Invalid room.")
    if new.category.is_shared:
        raise BookingError("Cannot move a private booking into a shared room.")
    if new.status in rs.UNSELLABLE_ROOM_STATUSES or (require_ready and new.status not in READY):
        raise AvailabilityConflict(f"Room {new.number} is not ready ({new.status}).")
    if _room_conflict(new, alloc.check_in, alloc.check_out, res):
        raise AvailabilityConflict(f"Room {new.number} is booked for these dates.")
    alloc.room = new
    alloc.save(update_fields=["room", "updated_at"])
    return new


@transaction.atomic
def check_in(reservation, *, user, assignments=None, request=None):
    """assignments: {allocation_id: room_id} to give guests a different room at the desk."""
    res = _lock_reservation(reservation)
    tenant = res.tenant
    if res.status not in (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID):
        raise BookingError(f"A reservation in status '{res.status}' cannot be checked in.")
    now = tenant_now(tenant)
    if res.check_in > now.date() and not tenant.settings.get("early_checkin"):
        raise BookingError("Early check-in is not enabled for this hotel.")
    if res.check_out <= now.date():
        raise BookingError("This stay has already ended.")
    allocs = list(res.allocations.select_for_update().select_related("room__category").filter(is_active=True))
    assignments = {str(k): v for k, v in (assignments or {}).items()}
    for a in allocs:
        if str(a.pk) in assignments and str(assignments[str(a.pk)]) != str(a.room_id):
            a.room = _move_allocation(res, a, assignments[str(a.pk)], require_ready=True)
    rooms = _lock_rooms({a.room_id for a in allocs})
    strict = tenant.settings.get("housekeeping_inspection_required", True)
    ready = READY if strict else READY + (Room.Status.DIRTY, Room.Status.CLEANING)
    for a in allocs:
        room = rooms[a.room_id]
        if not room.category.is_shared and room.status not in ready:
            raise AvailabilityConflict(f"Room {room.number} is not ready for occupancy ({room.status}).")
    for pk, room in rooms.items():
        if not room.category.is_shared:
            room.status = Room.Status.OCCUPIED
            room.save(update_fields=["status", "updated_at"])

    folio = Folio.objects.create(tenant=tenant, branch=res.branch, reservation=res, currency=res.currency)
    for a in allocs:
        nights = (a.check_out - a.check_in).days
        post_line(folio, FolioLine.Kind.ROOM_CHARGE, f"Room {a.room.number} x {nights} night(s)",
                  a.amount, user=user)
    if res.package_amount:
        post_line(folio, FolioLine.Kind.PACKAGE, f"Package: {res.package.name}", res.package_amount, user=user)
    if res.tax_amount:
        post_line(folio, FolioLine.Kind.TAX, "Taxes", res.tax_amount, user=user)
    if res.discount_amount:
        post_line(folio, FolioLine.Kind.DISCOUNT, "Discount", -res.discount_amount, user=user)
    if res.amount_paid:
        post_line(folio, FolioLine.Kind.PAYMENT, "Payment received before arrival", -res.amount_paid, user=user, method="prepaid")

    old = res.status
    res.status, res.actual_check_in = Reservation.Status.CHECKED_IN, timezone.now()
    res.save(update_fields=["status", "actual_check_in", "updated_at"])
    _activity(res, "checked_in", user, old, res.status)
    log_action("reservation.checked_in", request=request, user=user, tenant=tenant, branch=res.branch, resource=res)
    return res


@transaction.atomic
def check_out(reservation, *, user, allow_unpaid=False, request=None):
    res = _lock_reservation(reservation)
    tenant = res.tenant
    if res.status != Reservation.Status.CHECKED_IN:
        raise BookingError(f"A reservation in status '{res.status}' cannot be checked out.")
    folio = Folio.objects.select_for_update().get(reservation=res)
    now = tenant_now(tenant)
    allocs = list(res.allocations.select_for_update().select_related("room").filter(is_active=True))
    overstay = (now.date() - res.check_out).days
    if overstay > 0:
        for a in allocs:
            post_line(folio, FolioLine.Kind.EXTRA_NIGHT, f"Room {a.room.number}: {overstay} extra night(s)",
                      sum(pricing.nightly(a.room, a.bed, res.check_out, res.check_out + timedelta(days=overstay),
                                          stay_nights=res.nights + overstay, corporate=res.corporate_account).values()),
                      user=user)
    elif now.date() == res.check_out:
        fee = Decimal(str(tenant.settings.get("late_checkout_fee", 0)))
        cutoff = datetime.strptime(tenant.settings.get("check_out_time", "11:00"), "%H:%M").time()
        if fee > 0 and now.time() > cutoff and not any(
                line.kind == FolioLine.Kind.LATE_CHECKOUT for line in folio.lines.all()):
            post_line(folio, FolioLine.Kind.LATE_CHECKOUT, "Late check-out fee", fee, user=user)
    balance = folio.balance
    if balance > 0 and not allow_unpaid:
        raise BookingError(f"Outstanding balance of {balance} {folio.currency} must be settled before check-out.")
    rooms = _lock_rooms({a.room_id for a in allocs})
    for room in rooms.values():
        if not room.category.is_shared:
            room.status = Room.Status.DIRTY  # housekeeping must clean + inspect before it sells again
            room.save(update_fields=["status", "updated_at"])
            _request_cleaning(room, "Departure clean")
    res.allocations.update(is_active=False)
    folio.status = Folio.Status.CLOSED
    folio.save(update_fields=["status", "updated_at"])
    res.status, res.actual_check_out = Reservation.Status.CHECKED_OUT, timezone.now()
    res.save(update_fields=["status", "actual_check_out", "updated_at"])
    _activity(res, "checked_out", user, Reservation.Status.CHECKED_IN, res.status,
              note=f"balance={balance}" + (" (unpaid, authorised)" if balance > 0 else ""))
    log_action("reservation.checked_out", request=request, user=user, tenant=tenant, branch=res.branch, resource=res,
               new={"balance": str(balance), "allow_unpaid": allow_unpaid})
    from apps.payments.invoice import issue_invoice  # local import: payments depends on frontdesk
    issue_invoice(res, user=user, request=request)
    return res


@transaction.atomic
def extend_stay(reservation, new_check_out, *, user, request=None):
    res = _lock_reservation(reservation)
    if res.status not in (Reservation.Status.CHECKED_IN, Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID):
        raise BookingError("This reservation cannot be extended.")
    if new_check_out <= res.check_out:
        raise BookingError("New check-out must be after the current check-out.")
    if (new_check_out - res.check_in).days > rs.MAX_NIGHTS:
        raise BookingError("Stay too long.")
    allocs = list(res.allocations.select_for_update(of=("self",)).select_related("room", "bed").filter(is_active=True))
    _lock_rooms({a.room_id for a in allocs})
    for a in allocs:
        live = rs._live_allocations(res.check_out, new_check_out, timezone.now()).exclude(reservation=res)
        taken = live.filter(bed=a.bed) if a.bed_id else live.filter(room=a.room)
        if taken.exists() or RoomBlock.objects.filter(room=a.room, start_date__lt=new_check_out, end_date__gte=res.check_out).exists():
            raise AvailabilityConflict(f"Room {a.room.number} is not available until {new_check_out}.")
    extra_nights = (new_check_out - res.check_out).days
    rates = {a.pk: pricing.nightly(a.room, a.bed, res.check_out, new_check_out,
                                   stay_nights=(new_check_out - res.check_in).days, corporate=res.corporate_account)
             for a in allocs}
    extra = sum((v for r in rates.values() for v in r.values()), Decimal("0"))
    rate = Decimal(str(res.tenant.settings.get("tax_rate_percent", 0)))
    tax = _q(extra * rate / 100)
    try:
        for a in allocs:
            agreed = a.rates_between(a.check_in, a.check_out)  # freeze the old nights before adding new ones
            a.nightly_rates = {day: str(v) for day, v in {**agreed, **rates[a.pk]}.items()}
            a.check_out = new_check_out
            a.price_per_night = _q(a.amount / (new_check_out - a.check_in).days)
            a.save(update_fields=["check_out", "nightly_rates", "price_per_night", "updated_at"])
    except IntegrityError as exc:
        raise AvailabilityConflict("Room was just booked by someone else.") from exc
    old_out = res.check_out
    res.check_out = new_check_out
    res.subtotal, res.tax_amount = res.subtotal + _q(extra), res.tax_amount + tax
    res.total = res.subtotal + res.tax_amount - res.discount_amount
    res.save(update_fields=["check_out", "subtotal", "tax_amount", "total", "updated_at"])
    folio = Folio.objects.filter(reservation=res, status=Folio.Status.OPEN).first()
    if folio:
        post_line(folio, FolioLine.Kind.EXTRA_NIGHT, f"Extension: {extra_nights} extra night(s)", extra, user=user)
        if tax:
            post_line(folio, FolioLine.Kind.TAX, "Taxes on extension", tax, user=user)
    _activity(res, "extended", user, note=f"{old_out} -> {new_check_out}")
    log_action("reservation.extended", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=res,
               previous={"check_out": str(old_out)}, new={"check_out": str(new_check_out)})
    booking_emails.changed(res, f"Your stay now ends on {new_check_out} instead of {old_out}.")
    return res


@transaction.atomic
def transfer_room(reservation, allocation_id, new_room_id, *, user, request=None):
    res = _lock_reservation(reservation)
    if res.status != Reservation.Status.CHECKED_IN:
        raise BookingError("Only checked-in guests can be transferred.")
    alloc = res.allocations.select_for_update().select_related("room").filter(is_active=True, pk=allocation_id).first()
    if alloc is None:
        raise BookingError("Allocation not found.")
    old_room = alloc.room
    new = _move_allocation(res, alloc, new_room_id, require_ready=True)
    old_room = Room.objects.select_for_update().get(pk=old_room.pk)
    old_room.status = Room.Status.DIRTY
    old_room.save(update_fields=["status", "updated_at"])
    _request_cleaning(old_room, "Clean after room transfer")
    new.status = Room.Status.OCCUPIED
    new.save(update_fields=["status", "updated_at"])
    _activity(res, "room_transfer", user, note=f"{old_room.number} -> {new.number}")
    log_action("reservation.room_transfer", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=res,
               previous={"room": old_room.number}, new={"room": new.number})
    return res


@transaction.atomic
def add_charge(folio, kind, description, amount, *, user, request=None):
    folio = Folio.objects.select_for_update().get(pk=folio.pk)
    if kind not in CHARGE_KINDS:
        raise BookingError("Invalid charge type.")
    if Decimal(amount) <= 0:
        raise BookingError("Charge must be positive; use a reversal to correct mistakes.")
    line = post_line(folio, kind, description, amount, user=user)
    log_action("folio.charge_added", request=request, user=user, tenant=folio.tenant, branch=folio.branch, resource=line,
               new={"kind": kind, "amount": str(line.amount)})
    return line


@transaction.atomic
def record_payment(folio, amount, method, *, user, idempotency_key=None, request=None):
    """Cash / manual payments. (Provider payments such as Monime will post through the same entry point.)"""
    folio = Folio.objects.select_for_update().get(pk=folio.pk)
    if idempotency_key:
        existing = folio.lines.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False
    if Decimal(amount) <= 0:
        raise BookingError("Payment must be positive.")
    line = post_line(folio, FolioLine.Kind.PAYMENT, f"Payment ({method})", -Decimal(amount), user=user, method=method,
                     idempotency_key=idempotency_key)
    Reservation.objects.filter(pk=folio.reservation_id).update(amount_paid=F("amount_paid") + Decimal(amount))
    log_action("folio.payment_recorded", request=request, user=user, tenant=folio.tenant, branch=folio.branch, resource=line,
               new={"amount": str(amount), "method": method})
    return line, True


@transaction.atomic
def reverse_line(line, *, reason, user, request=None):
    folio = Folio.objects.select_for_update().get(pk=line.folio_id)
    if line.kind == FolioLine.Kind.REVERSAL or hasattr(line, "reversed_by"):
        raise BookingError("This line cannot be reversed.")
    try:
        rev = post_line(folio, FolioLine.Kind.REVERSAL, f"Reversal: {line.description} ({reason})", -line.amount,
                        user=user, reverses=line)
    except IntegrityError as exc:
        raise BookingError("Line already reversed.") from exc
    if line.kind == FolioLine.Kind.PAYMENT:
        from apps.payments.models import Payment  # local import: payments depends on frontdesk
        Payment.objects.filter(folio_line=line).update(status=Payment.Status.REVERSED)
        Reservation.objects.filter(pk=folio.reservation_id).update(amount_paid=F("amount_paid") + line.amount)  # amount is negative
    log_action("folio.line_reversed", request=request, user=user, tenant=folio.tenant, branch=folio.branch, resource=rev,
               previous={"line": str(line.pk), "amount": str(line.amount)}, new={"reason": reason})
    return rev
