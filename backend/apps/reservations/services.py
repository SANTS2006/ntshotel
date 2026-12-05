"""Availability + reservation lifecycle. All inventory-changing work happens inside transactions with row locks;
on PostgreSQL a DB exclusion constraint (migration 0002) is the final guard against overlapping allocations."""
import secrets
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify, notify_user
from apps.marketing import pricing
from apps.marketing.services import PromoError, apply_package, apply_promotion
from apps.rooms.models import Bed, Room, RoomBlock

from . import emails, payment_options
from .models import BookingActivity, Guest, Reservation, ReservationRoom

HOLD_STATUSES = (Reservation.Status.PENDING, Reservation.Status.AWAITING_PAYMENT)
CANCELLABLE = (Reservation.Status.PENDING, Reservation.Status.AWAITING_PAYMENT, Reservation.Status.CONFIRMED,
               Reservation.Status.PARTIALLY_PAID)
UNSELLABLE_ROOM_STATUSES = (Room.Status.OUT_OF_SERVICE, Room.Status.MAINTENANCE)
ONLINE_HOLD_MINUTES = 15
MAX_NIGHTS = 365


class BookingError(Exception):
    """Business rule violation -> HTTP 400."""


class AvailabilityConflict(BookingError):
    """Requested inventory is no longer free -> HTTP 409."""


def validate_dates(check_in, check_out, *, allow_past=False):
    if check_out <= check_in:
        raise BookingError("Check-out must be after check-in.")
    if (check_out - check_in).days > MAX_NIGHTS:
        raise BookingError(f"Stays are limited to {MAX_NIGHTS} nights.")
    if not allow_past and check_in < timezone.localdate():
        raise BookingError("Check-in cannot be in the past.")


@transaction.atomic
def expire_stale_holds(now=None):
    """Release inventory held by unpaid online reservations whose hold lapsed."""
    now = now or timezone.now()
    stale = Reservation.objects.select_for_update().filter(status__in=HOLD_STATUSES, hold_expires_at__lte=now)
    ids = [r.pk for r in stale.order_by("pk")]
    if not ids:
        return 0
    ReservationRoom.objects.filter(reservation_id__in=ids).update(is_active=False)
    Reservation.objects.filter(pk__in=ids).update(status=Reservation.Status.EXPIRED)
    for r in Reservation.objects.filter(pk__in=ids):
        BookingActivity.objects.create(tenant=r.tenant, reservation=r, action="expired",
                                       from_status="awaiting_payment", to_status="expired", note="Payment hold lapsed")
    return len(ids)


def _live_allocations(ci, co, now):
    """Allocations that currently hold inventory for the period (ignores lapsed holds)."""
    lapsed = Q(reservation__status__in=HOLD_STATUSES, reservation__hold_expires_at__lte=now)
    return ReservationRoom.objects.filter(is_active=True, check_in__lt=co, check_out__gt=ci).exclude(lapsed)


def available_inventory(*, tenant, check_in, check_out, adults=1, children=0, branch=None, category=None):
    """Read-only search. Returns (private_rooms, shared_rooms_with_free_beds)."""
    now = timezone.now()
    rooms = Room.objects.filter(tenant=tenant, is_active=True, category__is_active=True).exclude(
        status__in=UNSELLABLE_ROOM_STATUSES).select_related("category", "branch")
    if branch is not None:
        rooms = rooms.filter(branch=branch)
    if category is not None:
        rooms = rooms.filter(category=category)
    blocked = RoomBlock.objects.filter(tenant=tenant, start_date__lt=check_out, end_date__gte=check_in).values("room_id")
    rooms = rooms.exclude(pk__in=blocked)
    live = _live_allocations(check_in, check_out, now)
    taken_rooms = live.filter(bed__isnull=True).values("room_id")
    taken_beds = set(live.filter(bed__isnull=False).values_list("bed_id", flat=True))

    private, shared = [], []
    for room in rooms.exclude(pk__in=taken_rooms).order_by("number"):
        if room.category.is_shared:
            free = [b for b in room.beds.filter(is_active=True) if b.pk not in taken_beds]
            if free:
                shared.append((room, free))
        else:
            if adults <= room.max_adults and adults + children <= room.max_adults + room.max_children:
                private.append(room)
    return private, shared


def _money(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def new_reference():
    return "BK-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))


def price_items(*, tenant, rooms, items, check_in, check_out, online=False, promo_code="", package_id=None,
                corporate_account=None, rate_discount=Decimal("0")):
    """Price the chosen rooms. Sets "rates" and "price" on each item. Call inside a transaction: a promotion row is
    locked while it is checked."""
    nights = (check_out - check_in).days
    subtotal = Decimal("0")
    priced = []
    if corporate_account is not None:
        if online or corporate_account.tenant_id != tenant.pk or not corporate_account.is_active:
            raise BookingError("That corporate account is not available.")
        if promo_code or package_id:
            raise BookingError("A corporate rate cannot be combined with a promo code or package.")
    rules = pricing.rules_for(tenant, check_in, check_out)
    occupancy = {}  # priced against occupancy before this booking
    for it in items:
        room, bed = rooms[it["room"].pk], it.get("bed")
        rates = pricing.nightly(room, bed, check_in, check_out, rules, corporate=corporate_account, cache=occupancy)
        amount = sum(rates.values(), Decimal("0"))
        it["rates"], it["price"] = {d: str(v) for d, v in rates.items()}, _money(amount / nights)
        subtotal += amount
        priced.append((room.category_id, amount))
    promotion, discount = None, Decimal("0")
    package, package_amount = None, Decimal("0")
    if package_id and promo_code:
        raise BookingError("A promo code cannot be combined with a package.")
    if package_id:
        try:
            package, discount, package_amount = apply_package(tenant=tenant, package_id=package_id, nights=nights,
                                                              lines=priced)
        except PromoError as exc:
            raise BookingError(str(exc)) from exc
        subtotal += package_amount
    elif promo_code:
        try:
            promotion, discount = apply_promotion(tenant=tenant, code=promo_code, nights=nights, lines=priced)
        except PromoError as exc:
            raise BookingError(str(exc)) from exc
    if rate_discount:  # on what is left after any offer
        discount += _money((subtotal - discount) * rate_discount / 100)
    rate = Decimal(str(tenant.settings.get("tax_rate_percent", 0)))
    tax = _money((subtotal - discount) * rate / 100)
    return {"subtotal": _money(subtotal), "discount": discount, "tax": tax, "tax_rate": rate,
            "total": _money(subtotal) + tax - discount, "promotion": promotion, "package": package,
            "package_amount": package_amount}


@transaction.atomic
def create_reservation(*, tenant, branch, guest, items, check_in, check_out, adults, children=0, source,
                       user=None, request=None, special_requests="", online=False, promo_code="",
                       package_id=None, corporate_account=None, notify_guest=True, payment_option=""):
    """
    items: [{"room": Room, "bed": Bed|None}]. Walk-in/staff bookings are CONFIRMED; online bookings hold inventory
    for ONLINE_HOLD_MINUTES awaiting payment, unless the guest chose to pay at the hotel. Totals are computed here, never taken from the client.
    """
    validate_dates(check_in, check_out, allow_past=not online and source == Reservation.Source.WALK_IN)
    if not items:
        raise BookingError("Select at least one room.")
    if guest.tenant_id != tenant.pk or guest.anonymised_at:
        raise BookingError("Invalid guest.")
    room_ids = sorted({i["room"].pk for i in items})
    # Deterministic lock order prevents deadlocks between concurrent bookings.
    rooms = {r.pk: r for r in Room.objects.select_for_update().select_related("category")
             .filter(pk__in=room_ids, tenant=tenant, branch=branch, is_active=True).order_by("pk")}
    if len(rooms) != len(room_ids):
        raise BookingError("One or more rooms are invalid for this branch.")
    expire_stale_holds()
    now = timezone.now()
    live = _live_allocations(check_in, check_out, now)
    blocked = set(RoomBlock.objects.filter(room_id__in=room_ids, start_date__lt=check_out, end_date__gte=check_in)
                  .values_list("room_id", flat=True))
    seen = set()
    for it in items:
        room, bed = rooms[it["room"].pk], it.get("bed")
        key = ("bed", bed.pk) if bed else ("room", room.pk)
        if key in seen:
            raise BookingError("The same room or bed was selected twice.")
        seen.add(key)
        if room.status in UNSELLABLE_ROOM_STATUSES or room.pk in blocked:
            raise AvailabilityConflict(f"Room {room.number} is not available for these dates.")
        if room.category.is_shared != (bed is not None):
            raise BookingError(f"Room {room.number}: beds are required for shared rooms and not allowed otherwise.")
        if bed is not None:
            if bed.room_id != room.pk or not bed.is_active:
                raise BookingError("Invalid bed selection.")
            if live.filter(bed=bed).exists() or live.filter(room=room, bed__isnull=True).exists():
                raise AvailabilityConflict(f"Bed {bed.label} in room {room.number} is already booked.")
        else:
            if live.filter(room=room).exists():
                raise AvailabilityConflict(f"Room {room.number} is already booked for these dates.")

    capacity = sum(1 for i in items if i.get("bed")) + sum(
        rooms[pk].max_adults + rooms[pk].max_children for pk in room_ids if not rooms[pk].category.is_shared)
    if adults + children > capacity:
        raise BookingError("Too many guests for the selected rooms/beds.")

    deposit, rate_discount, pay_later = None, Decimal("0"), False
    if payment_option:
        if not online or payment_option not in payment_options.available(tenant):
            raise BookingError("That way of paying is not offered.")
        deposit, rate_discount = payment_options.rules(tenant, payment_option)
        pay_later = payment_option == payment_options.PAY_AT_HOTEL
    if pay_later:
        Guest.objects.select_for_update().get(pk=guest.pk)  # one at a time, so the limit holds
        waiting = Reservation.objects.filter(guest=guest, payment_option=payment_option, amount_paid=0,
                                             status=Reservation.Status.CONFIRMED, check_out__gte=_hotel_today(tenant))
        if waiting.count() >= payment_options.MAX_UNPAID_AT_HOTEL:
            raise BookingError("You already have bookings waiting to be paid at the hotel. "
                               "Pay for one now or contact the hotel.")
    held = online and not pay_later
    price = price_items(tenant=tenant, rooms=rooms, items=items, check_in=check_in, check_out=check_out,
                        online=online, promo_code=promo_code, package_id=package_id,
                        corporate_account=corporate_account, rate_discount=rate_discount)
    reservation = Reservation.objects.create(
        tenant=tenant, branch=branch, guest=guest, reference=new_reference(),
        status=Reservation.Status.AWAITING_PAYMENT if held else Reservation.Status.CONFIRMED,
        payment_option=payment_option, deposit_percent=deposit, rate_discount_percent=rate_discount,
        source=source, check_in=check_in, check_out=check_out, adults=adults, children=children,
        hold_expires_at=now + timedelta(minutes=ONLINE_HOLD_MINUTES) if held else None,
        currency=tenant.currency, subtotal=price["subtotal"], tax_amount=price["tax"], total=price["total"],
        discount_amount=price["discount"], promotion=price["promotion"], package=price["package"],
        corporate_account=corporate_account, package_amount=price["package_amount"],
        special_requests=special_requests, created_by=user)
    try:
        with transaction.atomic():  # savepoint so an IntegrityError doesn't poison the outer transaction
            ReservationRoom.objects.bulk_create([
                ReservationRoom(tenant=tenant, branch=branch, reservation=reservation, room=rooms[it["room"].pk],
                                bed=it.get("bed"), check_in=check_in, check_out=check_out, price_per_night=it["price"],
                                nightly_rates=it["rates"])
                for it in items])
    except IntegrityError as exc:  # Postgres exclusion constraint = last line of defence
        raise AvailabilityConflict("Requested inventory was just booked by someone else.") from exc
    BookingActivity.objects.create(tenant=tenant, reservation=reservation, action="created", user=user,
                                   to_status=reservation.status, note=f"source={source}")
    if online:
        notify(tenant=tenant, branch=branch, permission="reservations.manage", kind="booking_created",
               title="New online booking", body=f"{reservation.reference}, {check_in} to {check_out}")
    log_action("reservation.created", request=request, user=user, tenant=tenant, branch=branch, resource=reservation,
               new={"reference": reservation.reference, "total": str(reservation.total)})
    # a held booking is confirmed when it is paid for; a stay entered after it ended needs no email
    if notify_guest and not held and check_out > timezone.localdate():
        emails.confirmed(reservation)
    return reservation


def cancellation_policy(tenant):
    policy = tenant.settings.get("cancellation_policy") or {}
    return {"free_days": int(policy.get("free_days", 0)),
            "fee_percent": Decimal(str(policy.get("fee_percent", 0))),
            "no_show_fee_percent": Decimal(str(policy.get("no_show_fee_percent", 0)))}


def _hotel_today(tenant):
    return timezone.now().astimezone(ZoneInfo(tenant.timezone or "UTC")).date()


def cancellation_quote(res, *, no_show=False):
    """What cancelling (or not turning up) costs under the hotel's policy, and what can be given back."""
    policy = cancellation_policy(res.tenant)
    fee = Decimal("0.00")
    if res.status in (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID):  # unpaid holds are free
        if res.payment_option == payment_options.NON_REFUNDABLE:
            fee = res.total
        elif no_show:
            fee = _money(res.total * policy["no_show_fee_percent"] / 100)
        elif (res.check_in - _hotel_today(res.tenant)).days < policy["free_days"]:
            fee = _money(res.total * policy["fee_percent"] / 100)
    fee = min(fee, res.total)
    return {"fee": fee, "paid": res.amount_paid, "refundable": max(res.amount_paid - fee, Decimal("0.00")),
            "still_owed": max(fee - res.amount_paid, Decimal("0.00")), "currency": res.currency,
            "free_days": policy["free_days"]}


def _release(res, new_status, action, *, user, request, reason, fee, notify_guest=True):
    old = res.status
    res.status, res.cancellation_fee, res.cancelled_at = new_status, fee, timezone.now()
    res.save(update_fields=["status", "cancellation_fee", "cancelled_at", "updated_at"])
    res.allocations.update(is_active=False)
    label = action.replace("_", "-")
    note = f"{reason} (fee {fee})" if fee else reason
    BookingActivity.objects.create(tenant=res.tenant, reservation=res, action=action, user=user, from_status=old,
                                   to_status=res.status, note=note[:300])
    notify(tenant=res.tenant, branch=res.branch, permission="reservations.manage", kind=f"booking_{action}", exclude=user,
           title=f"Booking {label}", body=res.reference)
    if res.guest.user_id != getattr(user, "pk", None):
        notify_user(res.guest.user, f"booking_{action}", f"Your booking was marked {label}", res.reference,
                    skip=("email",))  # the email below says more
    log_action(f"reservation.{action}", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=res,
               previous={"status": old}, new={"status": res.status, "fee": str(fee)})
    if fee:
        from apps.payments.invoice import issue_invoice  # local import: payments depends on reservations
        issue_invoice(res, user=user, request=request)
    if notify_guest:
        emails.cancelled(res, no_show=action == "no_show")
    return res


@transaction.atomic
def cancel_reservation(reservation, *, user=None, request=None, reason="", waive_fee=False, notify_guest=True):
    res = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if res.status not in CANCELLABLE:
        raise BookingError(f"A reservation in status '{res.status}' cannot be cancelled.")
    if waive_fee and not reason.strip():
        raise BookingError("Give a reason for waiving the fee.")
    fee = Decimal("0.00") if waive_fee else cancellation_quote(res)["fee"]
    return _release(res, Reservation.Status.CANCELLED, "cancelled", user=user, request=request, reason=reason, fee=fee,
                    notify_guest=notify_guest)


@transaction.atomic
def mark_no_show(reservation, *, user, request=None, reason="", waive_fee=False):
    res = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if res.status not in (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID):
        raise BookingError("Only confirmed bookings can be marked as a no-show.")
    if res.check_in > _hotel_today(res.tenant):
        raise BookingError("The arrival date has not been reached.")
    if waive_fee and not reason.strip():
        raise BookingError("Give a reason for waiving the fee.")
    fee = Decimal("0.00") if waive_fee else cancellation_quote(res, no_show=True)["fee"]
    return _release(res, Reservation.Status.NO_SHOW, "no_show", user=user, request=request, reason=reason, fee=fee)
