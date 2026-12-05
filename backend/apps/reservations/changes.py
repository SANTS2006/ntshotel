"""Changing a booking before arrival: its dates and guest numbers, or which room it is in. Staff can change any booking
that has not started, including an unpaid online hold. Guests can change their own within the limits in `guest_block`.

Nights that stay in the booking keep the price already agreed; only added nights are priced at today's rates. A promo
discount is worked out again on the new stay and dropped if the stay no longer qualifies.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify, notify_user
from apps.marketing import pricing
from apps.payments.models import Payment
from apps.rooms.models import Bed, Room, RoomBlock

from . import emails, payment_options, services
from .models import BookingActivity, Reservation, ReservationReminder, ReservationRoom

BookingError, Conflict = services.BookingError, services.AvailabilityConflict
CHANGEABLE = (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID, *services.HOLD_STATUSES)


def _check_open(res):
    """The booking has not started, ended or lapsed, and no payment for it is half way through."""
    if res.status not in CHANGEABLE:
        raise BookingError("This booking cannot be changed before arrival. During a stay, use Extend or Move room.")
    if res.status in services.HOLD_STATUSES and res.hold_expires_at and res.hold_expires_at <= timezone.now():
        raise BookingError("The time to pay for this booking has run out. Please book again.")
    if Payment.objects.filter(reservation=res, status=Payment.Status.PENDING).exists():
        raise BookingError("An online payment is in progress for this booking. Try again when it has finished.")


def _discount(res, nights, lines):
    """(discount, note) for the new stay. `lines` = [(category_id, room amount)]."""
    rooms = sum((a for _, a in lines), Decimal("0"))
    if res.package_id:
        if nights < res.package.min_nights:
            raise BookingError(f"The package on this booking needs at least {res.package.min_nights} nights.")
        return services._money(rooms * res.package.room_discount_percent / 100), ""
    promo = res.promotion
    if promo is None:
        return Decimal("0.00"), ""
    eligible_ids = set(promo.categories.values_list("pk", flat=True))
    eligible = sum((a for c, a in lines if not eligible_ids or c in eligible_ids), Decimal("0"))
    if nights < promo.min_nights or rooms < promo.min_amount or not eligible:
        return Decimal("0.00"), f"The offer {promo.code} no longer applies to this stay."
    value = eligible * promo.value / 100 if promo.kind == "percent" else promo.value
    return services._money(min(value, eligible)), ""


def _plan(res, check_in, check_out, adults, children):
    """What the change would mean. Raises if it cannot be made. Changes nothing."""
    _check_open(res)
    dates_change = (check_in, check_out) != (res.check_in, res.check_out)
    if not dates_change and (adults, children) == (res.adults, res.children):
        raise BookingError("Nothing was changed.")
    services.validate_dates(check_in, check_out, allow_past=True)
    if check_in != res.check_in and check_in < services._hotel_today(res.tenant):
        raise BookingError("Arrival cannot be moved to a date that has passed.")
    if check_out <= services._hotel_today(res.tenant):
        raise BookingError("Departure must be after today.")

    allocations = list(res.allocations.filter(is_active=True).select_related("room__category", "bed"))
    rooms = {a.room_id: a.room for a in allocations}
    capacity = sum(1 for a in allocations if a.bed_id) + sum(
        r.max_adults + r.max_children for r in rooms.values() if not r.category.is_shared)
    if adults + children > capacity:
        raise BookingError("Too many guests for the booked rooms or beds.")
    if dates_change:
        live = services._live_allocations(check_in, check_out, timezone.now()).exclude(reservation=res)
        for a in allocations:
            if a.room.status in services.UNSELLABLE_ROOM_STATUSES or RoomBlock.objects.filter(
                    room=a.room, start_date__lt=check_out, end_date__gte=check_in).exists():
                raise Conflict(f"Room {a.room.number} is not available for these dates.")
            if a.bed_id:
                taken = live.filter(bed=a.bed).exists() or live.filter(room=a.room, bed__isnull=True).exists()
            else:
                taken = live.filter(room=a.room).exists()
            if taken:
                raise Conflict(f"Room {a.room.number} is already booked for these dates.")

    nights = (check_out - check_in).days
    wanted = [check_in + timedelta(days=n) for n in range(nights)]
    cache, new_rates, lines = {}, {}, []
    for a in allocations:
        agreed = a.rates_between(a.check_in, a.check_out)
        fresh = {}
        if any(d.isoformat() not in agreed for d in wanted):
            fresh = pricing.nightly(a.room, a.bed, check_in, check_out, stay_nights=nights,
                                    corporate=res.corporate_account, cache=cache)
        rates = {d.isoformat(): Decimal(str(agreed.get(d.isoformat(), fresh.get(d.isoformat())))) for d in wanted}
        new_rates[a.pk] = rates
        lines.append((a.room.category_id, sum(rates.values(), Decimal("0"))))
    discount, note = _discount(res, nights, lines)
    subtotal = services._money(sum((x for _, x in lines), Decimal("0")) + res.package_amount)
    if res.rate_discount_percent:  # the saving agreed for a non-refundable booking
        discount += services._money((subtotal - discount) * res.rate_discount_percent / 100)
    percent = Decimal(str(res.tenant.settings.get("tax_rate_percent", 0)))
    tax = services._money((subtotal - discount) * percent / 100)
    total = subtotal + tax - discount
    return {"allocations": allocations, "rates": new_rates, "subtotal": subtotal, "discount": discount, "tax": tax,
            "total": total, "note": note, "dates_change": dates_change}


def figures(res, plan):
    return {"currency": res.currency, "old_total": res.total, "new_total": plan["total"],
            "difference": plan["total"] - res.total, "discount": plan["discount"], "tax": plan["tax"],
            "paid": res.amount_paid, "balance": max(plan["total"] - res.amount_paid, Decimal("0.00")),
            "to_refund": max(res.amount_paid - plan["total"], Decimal("0.00")), "note": plan["note"]}


def guest_block(res):
    """Why the guest may not change this booking themselves, or "" if they may."""
    if res.status not in CHANGEABLE:
        return "This booking can no longer be changed."
    if not res.tenant.settings.get("guest_changes_enabled", True):
        return "This hotel makes changes itself. Please contact them."
    if res.group_id or res.corporate_account_id:
        return "The hotel arranged this booking. Please contact them to change it."
    if res.status in services.HOLD_STATUSES:
        return ""
    if res.payment_option == payment_options.NON_REFUNDABLE:
        return "This is a non-refundable booking, so it cannot be changed online. Please contact the hotel."
    if res.check_in <= services._hotel_today(res.tenant):
        return "It is too close to arrival to change this online. Please contact the hotel."
    if services.cancellation_quote(res)["fee"]:
        return "A cancellation fee already applies, so changes are closed online. Please contact the hotel."
    return ""


def _check_guest(res, check_in, check_out):
    reason = guest_block(res)
    if reason:
        raise BookingError(reason)
    if res.amount_paid > 0 and (check_out - check_in).days > res.nights:
        raise BookingError("You have already paid towards this booking. Contact the hotel to add nights.")


def quote(reservation, *, check_in, check_out, adults, children, by_guest=False):
    if by_guest:
        _check_guest(reservation, check_in, check_out)
    return figures(reservation, _plan(reservation, check_in, check_out, adults, children))


def _lock(reservation):
    return Reservation.objects.select_for_update(of=("self",)).select_related("tenant", "branch", "guest") \
        .get(pk=reservation.pk)


def _tell_guest(res, user, what):
    """Nothing is sent about an unpaid hold: it is not a booking the guest has been told is confirmed."""
    if res.guest.user_id != getattr(user, "pk", None):
        notify_user(res.guest.user, "booking_changed", "Your booking has changed", res.reference, skip=("email",))
    if res.status not in services.HOLD_STATUSES:
        emails.changed(res, what)


@transaction.atomic
def change(reservation, *, check_in, check_out, adults, children, expected_total=None, user=None, request=None,
           by_guest=False):
    # rooms first, in the order bookings lock them, then this booking
    ids = reservation.allocations.filter(is_active=True).values_list("room_id", flat=True)
    list(Room.objects.select_for_update().filter(pk__in=list(ids)).order_by("pk"))
    services.expire_stale_holds()
    res = _lock(reservation)
    if by_guest:
        _check_guest(res, check_in, check_out)
    plan = _plan(res, check_in, check_out, adults, children)
    if expected_total is not None and expected_total != plan["total"]:
        raise Conflict("The price changed since you looked. Check the new figures and try again.")
    before = {"check_in": str(res.check_in), "check_out": str(res.check_out), "adults": res.adults,
              "children": res.children, "total": str(res.total)}
    nights = (check_out - check_in).days
    try:
        with transaction.atomic():
            for a in plan["allocations"]:
                rates = plan["rates"][a.pk]
                ReservationRoom.objects.filter(pk=a.pk).update(
                    check_in=check_in, check_out=check_out, updated_at=timezone.now(),
                    nightly_rates={d: str(v) for d, v in rates.items()},
                    price_per_night=services._money(sum(rates.values(), Decimal("0")) / nights))
    except IntegrityError as exc:
        raise Conflict("A room was just booked by someone else.") from exc
    old_in = res.check_in
    res.check_in, res.check_out, res.adults, res.children = check_in, check_out, adults, children
    res.subtotal, res.discount_amount, res.tax_amount, res.total = (
        plan["subtotal"], plan["discount"], plan["tax"], plan["total"])
    if res.amount_paid > 0:
        res.status = Reservation.Status.CONFIRMED if res.amount_paid >= res.total else Reservation.Status.PARTIALLY_PAID
    res.save()
    if old_in != check_in:
        ReservationReminder.objects.filter(reservation=res).delete()  # remind again for the new date
    after = {"check_in": str(check_in), "check_out": str(check_out), "adults": adults, "children": children,
             "total": str(res.total)}
    BookingActivity.objects.create(
        tenant=res.tenant, reservation=res, action="changed", user=user, from_status=res.status, to_status=res.status,
        note=f"{before['check_in']}..{before['check_out']} -> {after['check_in']}..{after['check_out']}, "
             f"{before['total']} -> {after['total']}")
    log_action("reservation.changed", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=res,
               previous=before, new=after)
    if by_guest:
        notify(tenant=res.tenant, branch=res.branch, permission="reservations.manage", kind="booking_changed",
               title="A guest changed a booking", body=f"{res.reference}: {check_in} to {check_out}")
    who = "You changed" if by_guest else "The hotel changed"
    _tell_guest(res, user, f"{who} your booking. The new details are below.")
    return res


def _label(room, bed):
    return f"Room {room.number}" + (f" bed {bed.label}" if bed else "")


def _free_for(res, alloc, room, bed, now):
    """Why this allocation cannot move into the room or bed, or "" if it can."""
    if room.status in services.UNSELLABLE_ROOM_STATUSES or RoomBlock.objects.filter(
            room=room, start_date__lt=alloc.check_out, end_date__gte=alloc.check_in).exists():
        return f"{_label(room, bed)} is not available for these dates."
    live = services._live_allocations(alloc.check_in, alloc.check_out, now).exclude(pk=alloc.pk)
    if bed:
        taken = live.filter(bed=bed).exists() or live.filter(room=room, bed__isnull=True).exists()
    else:
        taken = live.filter(room=room).exists()
    return f"{_label(room, bed)} is already booked for these dates." if taken else ""


def _fits(res, alloc, room):
    """A shared booking is one guest per bed; private rooms must still hold everyone after the move."""
    if alloc.bed_id:
        return True
    others = [a for a in res.allocations.filter(is_active=True).select_related("room") if a.pk != alloc.pk]
    beds = sum(1 for a in others if a.bed_id)
    private = {a.room_id: a.room for a in others if not a.bed_id}
    private[room.pk] = room
    return res.adults + res.children <= beds + sum(r.max_adults + r.max_children for r in private.values())


def swap_options(res):
    """For each booked room or bed, what the guest could be moved to."""
    _check_open(res)
    now = timezone.now()
    rooms = list(Room.objects.filter(tenant=res.tenant, branch=res.branch, is_active=True, category__is_active=True)
                 .select_related("category").prefetch_related("beds").order_by("number"))
    out = []
    for alloc in res.allocations.filter(is_active=True).select_related("room", "bed"):
        choices = []
        for room in rooms:
            if room.category.is_shared != bool(alloc.bed_id):
                continue
            for bed in ([b for b in room.beds.all() if b.is_active] if alloc.bed_id else [None]):
                same = room.pk == alloc.room_id and (bed.pk if bed else None) == alloc.bed_id
                if not same and not _free_for(res, alloc, room, bed, now) and _fits(res, alloc, room):
                    choices.append({"room": str(room.pk), "bed": str(bed.pk) if bed else None,
                                    "title": f"{_label(room, bed)} ({room.category.name})"})
        out.append({"allocation": str(alloc.pk), "title": _label(alloc.room, alloc.bed), "choices": choices})
    return out


@transaction.atomic
def swap_room(reservation, *, allocation_id, room_id, bed_id=None, user, request=None):
    """Put a booking that has not started into a different room or bed. The agreed price stays."""
    current = reservation.allocations.filter(pk=allocation_id, is_active=True).values_list("room_id", flat=True)
    locked = {r.pk: r for r in Room.objects.select_for_update(of=("self",)).select_related("category")
              .filter(pk__in=[*current, room_id], tenant=reservation.tenant_id).order_by("pk")}
    services.expire_stale_holds()
    res = _lock(reservation)
    _check_open(res)
    alloc = res.allocations.select_related("room", "bed").filter(pk=allocation_id, is_active=True).first()
    if alloc is None:
        raise BookingError("That room is not part of this booking.")
    room = locked.get(room_id)
    if room is None or room.branch_id != res.branch_id or not room.is_active:
        raise BookingError("Invalid room.")
    if room.category.is_shared != bool(alloc.bed_id):
        raise BookingError("A private room can only be swapped for a private room, and a bed for a bed.")
    bed = None
    if alloc.bed_id:
        bed = Bed.objects.filter(pk=bed_id, room=room, is_active=True).first() if bed_id else None
        if bed is None:
            raise BookingError("Choose a bed in that room.")
    elif bed_id:
        raise BookingError("A private room has no bed to choose.")
    if room.pk == alloc.room_id and (bed.pk if bed else None) == alloc.bed_id:
        raise BookingError("Nothing was changed.")
    problem = _free_for(res, alloc, room, bed, timezone.now())
    if problem:
        raise Conflict(problem)
    if not _fits(res, alloc, room):
        raise BookingError("Too many guests for that room.")
    old = _label(alloc.room, alloc.bed)
    try:
        with transaction.atomic():
            alloc.room, alloc.bed = room, bed
            alloc.save(update_fields=["room", "bed", "updated_at"])
    except IntegrityError as exc:
        raise Conflict("That room was just booked by someone else.") from exc
    new = _label(room, bed)
    BookingActivity.objects.create(tenant=res.tenant, reservation=res, action="room_changed", user=user,
                                   from_status=res.status, to_status=res.status, note=f"{old} -> {new}")
    log_action("reservation.room_changed", request=request, user=user, tenant=res.tenant, branch=res.branch,
               resource=res, previous={"room": old}, new={"room": new})
    _tell_guest(res, user, "The hotel changed your room. The new details are below.")
    return res
