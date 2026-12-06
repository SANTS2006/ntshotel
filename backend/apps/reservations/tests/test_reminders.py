"""Guests are reminded once, at the right time in the hotel's own time zone."""
from datetime import date, datetime, time, timedelta, timezone as dt

import pytest
from django.utils import timezone

from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.guestcare.models import Notification
from apps.reports.tests.test_phase10 import D, _c, book, hotel  # noqa: F401  (fixtures)
from apps.reservations import reminders
from apps.reservations.models import Reservation, ReservationReminder

pytestmark = pytest.mark.django_db


@pytest.fixture
def mail(monkeypatch):
    out = []
    monkeypatch.setattr(reminders, "send_email", lambda to, subject, html, sender_name=None, **kw: out.append((to, subject, html)))
    return out


def at(hour):
    return datetime.combine(date.today(), time(hour), tzinfo=dt.utc)


def ready(**settings):
    h = hotel()
    h["t"].timezone = "UTC"
    h["t"].settings = {**h["t"].settings, **settings}
    h["t"].save()
    h["guest"].email = "guest@x.test"
    h["guest"].full_name = "A <b>Guest</b>"
    h["guest"].save()
    return h


def run(capture, hour=9):
    with capture(execute=True):
        return reminders.send_due_reminders(at(hour))


def test_each_reminder_is_sent_once_at_the_right_stage(mail, django_capture_on_commit_callbacks):
    h = ready()
    open_till(h["admin"])
    arriving, soon, far = book(h, 0, 0, 1), book(h, 1, 2, 4), book(h, 2, 9, 10)
    Reservation.objects.update(created_at=timezone.now() - timedelta(days=3))
    assert run(django_capture_on_commit_callbacks, hour=7) == 0  # too early in the morning
    assert run(django_capture_on_commit_callbacks) == 2
    assert run(django_capture_on_commit_callbacks) == 0
    assert sorted(m[1] for m in mail) == ["Hotel A: you arrive today", "Hotel A: your stay is coming up"]
    assert all("&lt;b&gt;" in m[2] and "<b>Guest" not in m[2] for m in mail)
    assert Notification.objects.filter(user=h["cust"], kind__startswith="booking_reminder_").count() == 2
    assert not ReservationReminder.objects.filter(reservation=far).exists()
    mail.clear()
    fd.check_in(arriving, user=h["admin"])
    arriving.refresh_from_db()
    Reservation.objects.filter(pk=arriving.pk).update(check_in=D(-1), check_out=D(0))
    assert run(django_capture_on_commit_callbacks) == 1
    assert mail[0][1] == "Hotel A: you check out today" and soon.reference not in mail[0][2]


def test_a_hotel_can_switch_reminders_off_and_new_bookings_are_not_chased(mail, django_capture_on_commit_callbacks):
    h = ready(reminder_days_before=0, check_in_reminder=False, check_out_reminder=False)
    book(h, 0, 0, 1)
    assert run(django_capture_on_commit_callbacks) == 0
    h["t"].settings = {**h["t"].settings, "reminder_days_before": 5}
    h["t"].save()
    book(h, 1, 2, 3)  # made just now: no "coming up" reminder the same day
    assert run(django_capture_on_commit_callbacks) == 0 and mail == []


def test_cancelled_bookings_get_nothing(mail, django_capture_on_commit_callbacks):
    h = ready()
    res = book(h, 0, 0, 1)
    Reservation.objects.filter(pk=res.pk).update(status=Reservation.Status.CANCELLED)
    assert run(django_capture_on_commit_callbacks) == 0
