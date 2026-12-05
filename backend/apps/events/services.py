from django.db import IntegrityError, transaction

from apps.audit_logs.service import log_action
from apps.cashiering import ledger
from apps.reservations.services import AvailabilityConflict, BookingError

from .models import EventBooking, EventInquiry, Venue


@transaction.atomic
def book_venue(*, venue, title, client_name, start_date, end_date, guests, amount=None, inquiry=None, client_email="",
               client_phone="", user=None, request=None):
    venue = Venue.objects.select_for_update().get(pk=venue.pk)  # serialises bookings per venue
    if not venue.is_active:
        raise BookingError("This venue is not available.")
    if end_date < start_date or (end_date - start_date).days > 60:
        raise BookingError("Invalid event dates.")
    if guests > venue.capacity:
        raise BookingError(f"This venue holds at most {venue.capacity} guests.")
    if EventBooking.objects.filter(venue=venue, status__in=EventBooking.HOLDING, start_date__lte=end_date,
                                   end_date__gte=start_date).exists():
        raise AvailabilityConflict("The venue is already booked for those dates.")
    if inquiry is not None and (inquiry.tenant_id != venue.tenant_id or inquiry.branch_id != venue.branch_id):
        raise BookingError("Invalid inquiry.")
    if amount is None:
        amount = venue.price_per_day * ((end_date - start_date).days + 1)
    try:
        with transaction.atomic():
            booking = EventBooking.objects.create(
                tenant=venue.tenant, branch=venue.branch, venue=venue, inquiry=inquiry, title=title, client_name=client_name,
                client_email=client_email, client_phone=client_phone, start_date=start_date, end_date=end_date,
                guests=guests, amount=amount)
    except IntegrityError as exc:
        raise AvailabilityConflict("The venue was just booked by someone else.") from exc
    if inquiry:
        inquiry.status = EventInquiry.Status.BOOKED
        inquiry.save(update_fields=["status", "updated_at"])
    log_action("event.booked", request=request, user=user, tenant=venue.tenant, branch=venue.branch, resource=booking,
               new={"amount": str(amount)})
    return booking


NEXT = {"tentative": {"confirmed", "cancelled"}, "confirmed": {"completed", "cancelled"}}


@transaction.atomic
def set_status(booking, status, *, user, request=None):
    booking = EventBooking.objects.select_for_update().get(pk=booking.pk)
    if status not in NEXT.get(booking.status, set()):
        raise BookingError(f"Cannot move an event from '{booking.status}' to '{status}'.")
    old, booking.status = booking.status, status
    booking.save(update_fields=["status", "updated_at"])
    log_action("event.status", request=request, user=user, branch=booking.branch, resource=booking,
               previous={"status": old}, new={"status": status})
    return booking


@transaction.atomic
def record_event_payment(booking, *, amount, method, reference="", user, request=None):
    booking = EventBooking.objects.select_for_update().get(pk=booking.pk)
    if booking.status == "cancelled":
        raise BookingError("This event was cancelled.")
    if amount > booking.balance:
        raise BookingError("Payment exceeds the outstanding balance.")
    ledger.record(sale={"event": booking}, amount=amount, method=method, reference=reference, user=user)
    log_action("event.payment", request=request, user=user, branch=booking.branch, resource=booking,
               new={"amount": str(amount), "method": method})
    return booking
