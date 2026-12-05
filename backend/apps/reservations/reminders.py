"""Booking, check-in and check-out reminders to guests.

Each reminder is recorded before it is sent and the record is unique per booking and kind, so running the task twice
(or two workers at once) never emails a guest twice. Reminders go out from 08:00 in the hotel's own time zone.
"""
import logging
from datetime import timedelta
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.guestcare.services import notify_user
from apps.notifications.email import branded, send_email
from apps.tenants.models import Tenant

from .models import Reservation, ReservationReminder

logger = logging.getLogger(__name__)
SEND_FROM_HOUR = 8
EXPECTED = (Reservation.Status.CONFIRMED, Reservation.Status.PARTIALLY_PAID)
Kind = ReservationReminder.Kind


def _local_now(tenant, now):
    try:
        return now.astimezone(ZoneInfo(tenant.timezone or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        return now


def _due(tenant, today):
    """(kind, bookings) for what this hotel has switched on."""
    base = Reservation.objects.filter(tenant=tenant).select_related("guest", "guest__user", "tenant")
    days = int(tenant.settings.get("reminder_days_before", 2))
    if days > 0:
        # a window, not one exact day, so a missed run still sends; never on the day the booking was made
        yield Kind.BOOKING, base.filter(status__in=EXPECTED, check_in__gt=today, check_in__lte=today + timedelta(days=days),
                                        created_at__lt=timezone.now() - timedelta(hours=12))
    if tenant.settings.get("check_in_reminder", True):
        yield Kind.CHECK_IN, base.filter(status__in=EXPECTED, check_in=today)
    if tenant.settings.get("check_out_reminder", True):
        yield Kind.CHECK_OUT, base.filter(status=Reservation.Status.CHECKED_IN, check_out=today)


def _words(kind, res):
    options = res.tenant.settings
    arrive, leave = options.get("check_in_time", "14:00"), options.get("check_out_time", "11:00")
    if kind == Kind.BOOKING:
        return "Your stay is coming up", f"We look forward to seeing you on {res.check_in}. Check-in is from {arrive}."
    if kind == Kind.CHECK_IN:
        return "You arrive today", f"Check-in is from {arrive}. Please bring identification."
    return "You check out today", f"Check-out is by {leave}. Please settle any balance at reception."


def _send(kind, res):
    title, line = _words(kind, res)
    t = res.tenant
    if res.guest.email:
        body = (f"<p>Hello {escape(res.guest.full_name)},</p><p>{escape(line)}</p>"
                f"<p>Booking <b>{escape(res.reference)}</b>, {res.check_in} to {res.check_out}.</p>"
                + (f"<p>Questions? Call {escape(t.contact_phone)}.</p>" if t.contact_phone else ""))
        send_email(res.guest.email, f"{t.name}: {title.lower()}", branded(t, title, body), sender_name=t.name)
    # in the app too; the email above is the email copy, so do not send a second one
    notify_user(res.guest.user, f"booking_reminder_{kind}", title, f"{res.reference}: {line}", skip=("email",))


def send_due_reminders(now=None):
    now = now or timezone.now()
    sent = 0
    for tenant in Tenant.objects.filter(status=Tenant.Status.ACTIVE):
        local = _local_now(tenant, now)
        if local.hour < SEND_FROM_HOUR:
            continue
        for kind, bookings in _due(tenant, local.date()):
            for res in bookings.exclude(reminders__kind=kind):
                if not (res.guest.email or res.guest.user_id):
                    continue
                try:
                    with transaction.atomic():
                        mine = ReservationReminder.objects.create(tenant=tenant, reservation=res, kind=kind)
                        # a guest holding several rooms of one group hears from us once
                        told = res.group_id and ReservationReminder.objects.filter(
                            kind=kind, reservation__group_id=res.group_id, reservation__guest_id=res.guest_id
                        ).exclude(pk=mine.pk).exists()
                        if not told:
                            transaction.on_commit(lambda k=kind, r=res: _send(k, r), robust=True)
                    sent += 0 if told else 1
                except IntegrityError:
                    continue  # another worker has it
    return sent
