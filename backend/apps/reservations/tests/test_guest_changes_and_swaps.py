"""Guests change their own bookings within limits, unpaid holds can be changed, rooms can be swapped before arrival."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.cashiering.testing import open_till
from apps.payments import services as pay
from apps.payments.models import Payment
from apps.reports.tests.test_phase10 import D, _c, api, book, hotel  # noqa: F401  (fixtures)
from apps.reservations import emails, services
from apps.reservations.models import Reservation

pytestmark = pytest.mark.django_db


@pytest.fixture
def mail(monkeypatch):
    out = []
    monkeypatch.setattr(emails, "send_email", lambda to, subject, html, sender_name=None, **kw: out.append((to, subject, html)))
    return out


def ready(*args):
    h = hotel(*args)
    h["cust"].email_verified = True
    h["cust"].save()
    h["guest"].user, h["guest"].email = h["cust"], "guest@x.test"
    h["guest"].save()
    return h


def hold(h, room=0, ci=10, co=12):
    return services.create_reservation(
        tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["rooms"][room], "bed": None}],
        check_in=D(ci), check_out=D(co), adults=1, source="online", user=h["cust"], online=True)


def url(res, what):
    return f"/api/v1/my/bookings/{res.pk}/{what}/"


def test_guest_changes_their_own_booking_after_seeing_the_price(mail, django_capture_on_commit_callbacks):
    h = ready()
    res = book(h, 0, 10, 12)
    me = api(h["cust"])
    assert me.get(url(res, "change-quote")).json()["allowed"] is True
    body = {"check_in": str(D(20)), "check_out": str(D(22))}
    q = me.post(url(res, "change-quote"), body, format="json")
    assert q.status_code == 200, q.content
    assert me.post(url(res, "change"), body, format="json").status_code == 400  # must say what they saw
    assert me.post(url(res, "change"), {**body, "expected_total": "1"}, format="json").status_code == 409
    with django_capture_on_commit_callbacks(execute=True):
        r = me.post(url(res, "change"), {**body, "expected_total": q.json()["new_total"]}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["check_in"] == str(D(20))
    assert "You changed your booking" in mail[-1][2]


def test_guest_limits_fee_window_paid_extension_and_hotel_switch():
    h = ready()
    open_till(h["admin"])
    me = api(h["cust"])
    res = book(h, 0, 10, 12)
    longer = {"check_out": str(D(13))}
    assert me.post(url(res, "change-quote"), longer, format="json").status_code == 200  # nothing paid yet
    pay.record_manual_payment(res, Decimal("50"), "cash", user=h["admin"])
    r = me.post(url(res, "change-quote"), longer, format="json")
    assert r.status_code == 400 and "add nights" in r.json()["error"]["detail"]

    h["t"].settings = {**h["t"].settings, "cancellation_policy": {"free_days": 30, "fee_percent": "50"}}
    h["t"].save()
    rules = me.get(url(res, "change-quote")).json()
    assert rules["allowed"] is False and "fee" in rules["reason"]
    assert me.post(url(res, "change"), {"adults": 2, "expected_total": "200"}, format="json").status_code == 400

    h["t"].settings = {**h["t"].settings, "cancellation_policy": {}, "guest_changes_enabled": False}
    h["t"].save()
    assert me.get(url(res, "change-quote")).json()["allowed"] is False
    # staff are not bound by the guest limits
    assert api(h["admin"]).post(f"/api/v1/reservations/{res.pk}/change/", longer, format="json").status_code == 200


def test_a_guest_cannot_reach_someone_elses_booking():
    h, other = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    res = book(h, 0, 10, 12)
    them = api(other["cust"])
    assert them.get(url(res, "change-quote")).status_code == 404
    assert them.post(url(res, "change"), {"adults": 2, "expected_total": "200"}, format="json").status_code == 404
    assert api(h["admin"]).get(url(res, "change-quote")).status_code == 403


def test_an_unpaid_online_hold_can_be_changed_without_gaining_time(mail, django_capture_on_commit_callbacks):
    h = ready()
    res = hold(h)
    expires = res.hold_expires_at
    with django_capture_on_commit_callbacks(execute=True):
        r = api(h["cust"]).post(url(res, "change"), {"check_out": str(D(14)), "expected_total": "400.00"}, format="json")
    assert r.status_code == 200, r.content
    res.refresh_from_db()
    assert (res.status, res.total, res.hold_expires_at) == ("awaiting_payment", Decimal("400.00"), expires)
    assert mail == []
    assert api(h["admin"]).post(f"/api/v1/reservations/{res.pk}/change/", {"adults": 2}, format="json").status_code == 200


def test_a_hold_that_is_being_paid_or_has_lapsed_cannot_be_changed():
    h = ready()
    res = hold(h)
    Payment.objects.create(tenant=h["t"], branch=h["main"], reservation=res, reference="PAY-T", provider="monime",
                           method="online", amount=res.total, currency=res.currency)
    body = {"adults": 2, "expected_total": "200.00"}
    r = api(h["cust"]).post(url(res, "change"), body, format="json")
    assert r.status_code == 400 and "payment is in progress" in r.json()["error"]["detail"]
    Payment.objects.filter(reservation=res).update(status="cancelled")
    Reservation.objects.filter(pk=res.pk).update(hold_expires_at=timezone.now() - timedelta(minutes=1))
    assert api(h["cust"]).post(url(res, "change"), body, format="json").status_code == 400


def test_staff_swap_a_room_before_arrival_and_the_price_stays(mail, django_capture_on_commit_callbacks):
    h = ready()
    res, other = book(h, 0, 10, 12), book(h, 1, 11, 13)
    staff = api(h["admin"])
    base = f"/api/v1/reservations/{res.pk}"
    options = staff.get(f"{base}/swap-options/").json()
    assert [c["room"] for c in options[0]["choices"]] == [str(h["rooms"][2].pk)]
    allocation = options[0]["allocation"]
    taken = {"allocation": allocation, "room": str(h["rooms"][1].pk)}
    assert staff.post(f"{base}/swap-room/", taken, format="json").status_code == 409
    h["rooms"][2].category.base_price = Decimal("500")
    h["rooms"][2].category.save()
    with django_capture_on_commit_callbacks(execute=True):
        r = staff.post(f"{base}/swap-room/", {"allocation": allocation, "room": str(h["rooms"][2].pk)}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["total"] == "200.00"
    assert [a["room"] for a in r.json()["allocations"]] == [str(h["rooms"][2].pk)]
    assert "changed your room" in mail[-1][2]
    assert other.allocations.get().room_id == h["rooms"][1].pk


def test_swap_is_refused_across_hotels_and_for_guests():
    h, other = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    res = book(h, 0, 10, 12)
    allocation = str(res.allocations.get().pk)
    path = f"/api/v1/reservations/{res.pk}/swap-room/"
    foreign = {"allocation": allocation, "room": str(other["rooms"][0].pk)}
    assert api(h["admin"]).post(path, foreign, format="json").status_code in (400, 404)
    mine = {"allocation": allocation, "room": str(h["rooms"][1].pk)}
    assert api(other["admin"]).post(path, {**mine, "room": str(other["rooms"][1].pk)}, format="json").status_code == 404
    assert api(h["cust"]).post(path, mine, format="json").status_code == 403
    Reservation.objects.filter(pk=res.pk).update(status="checked_in")
    assert api(h["admin"]).post(path, mine, format="json").status_code == 400
