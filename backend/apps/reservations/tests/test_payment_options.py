"""Each hotel chooses how guests may pay online; the choice drives the hold, the deposit, the price and the refund."""
from decimal import Decimal

import pytest

from apps.payments import services as pay
from apps.reports.tests.test_phase10 import D, _c, api, hotel  # noqa: F401  (fixtures)
from apps.reservations import services
from apps.reservations.models import Reservation

pytestmark = pytest.mark.django_db
BASE = "/api/v1/public/hotels/hotel-a/"


def ready(**settings):
    h = hotel()
    h["cust"].email_verified = True
    h["cust"].save()
    h["t"].settings = {**h["t"].settings, **settings}
    h["t"].save()
    return h


def everything(**extra):
    return ready(online_payments_enabled=True, deposit_percent="30", non_refundable_discount_percent="10",
                 booking_payment_options=["pay_at_hotel", "deposit", "full", "non_refundable"], **extra)


def stay(h, room=0, **extra):
    return {"check_in": str(D(10)), "check_out": str(D(12)), "adults": 1,
            "items": [{"room": str(h["rooms"][room].pk)}], **extra}


def reserve(h, option=None, room=0):
    me = api(h["cust"])
    body = stay(h, room, **({"payment_option": option} if option else {}))
    q = me.post(BASE + "quote/", body, format="json")
    assert q.status_code == 200, q.content
    q = q.json()
    r = me.post(BASE + "bookings/", {**body, "accept_terms": True, "terms_version": q["terms"]["version"],
                                     "expected_total": q["total"]}, format="json")
    return q, r


def test_a_hotel_that_has_not_chosen_behaves_as_before():
    h = ready(deposit_percent="50")
    quote, r = reserve(h)
    assert quote["payment_options"] == [] and "Payment" not in [s["title"] for s in quote["terms"]["sections"]]
    assert r.status_code == 201, r.content
    res = Reservation.objects.get()
    assert (res.status, res.payment_option, res.deposit_percent) == ("awaiting_payment", "deposit", Decimal("50"))
    assert pay.amount_due_online(res) == Decimal("100.00")


def test_pay_at_hotel_confirms_at_once_and_is_limited():
    h = everything()
    quote, r = reserve(h, "pay_at_hotel")
    assert quote["pay_now"] is None and quote["total"] == "200.00"
    assert r.status_code == 201, r.content
    assert (r.json()["status"], r.json()["hold_expires_at"]) == ("confirmed", None)
    assert reserve(h, "pay_at_hotel", room=1)[1].status_code == 201
    third = reserve(h, "pay_at_hotel", room=2)[1]
    assert third.status_code == 400 and "waiting to be paid" in third.json()["error"]["detail"]


def test_deposit_keeps_the_share_it_was_booked_with():
    h = everything()
    quote, r = reserve(h, "deposit")
    assert quote["pay_now"] == "60.00" and r.status_code == 201
    h["t"].settings = {**h["t"].settings, "deposit_percent": "90"}
    h["t"].save()
    assert pay.amount_due_online(Reservation.objects.get()) == Decimal("60.00")


def test_non_refundable_is_cheaper_costs_everything_to_cancel_and_is_closed_to_guest_changes():
    h = everything()
    quote, r = reserve(h, "non_refundable")
    assert (quote["total"], quote["discount"], quote["pay_now"]) == ("180.00", "20.00", "180.00")
    assert "cannot be refunded" in quote["terms"]["sections"][1]["text"]
    assert r.status_code == 201, r.content
    res = Reservation.objects.get()
    assert services.cancellation_quote(res)["fee"] == 0  # not yet paid for
    Reservation.objects.filter(pk=res.pk).update(status="confirmed", amount_paid=res.total)
    res.refresh_from_db()
    assert (services.cancellation_quote(res)["fee"], services.cancellation_quote(res)["refundable"]) == (res.total, 0)
    rules = api(h["cust"]).get(f"/api/v1/my/bookings/{res.pk}/change-quote/").json()
    assert rules["allowed"] is False and "non-refundable" in rules["reason"]
    # staff can still change it, and the saving still applies
    q = api(h["admin"]).post(f"/api/v1/reservations/{res.pk}/change-quote/", {"check_out": str(D(13))}, format="json")
    assert q.json()["new_total"] == "270.00"


def test_only_offered_options_can_be_booked():
    h = ready(online_payments_enabled=True, booking_payment_options=["full"])
    me = api(h["cust"])
    assert me.post(BASE + "quote/", stay(h, payment_option="pay_at_hotel"), format="json").status_code == 400
    r = me.post(BASE + "bookings/", stay(h, payment_option="pay_at_hotel", accept_terms=True, terms_version="x",
                                         expected_total="200"), format="json")
    assert r.status_code == 400 and Reservation.objects.count() == 0
    h["t"].settings = {**h["t"].settings, "online_payments_enabled": False}
    h["t"].save()
    r = me.post(BASE + "quote/", stay(h), format="json")
    assert r.status_code == 400 and "not taking online bookings" in r.json()["error"]["detail"]


def test_the_hotel_admin_chooses_and_nonsense_is_refused():
    h = ready()
    staff = api(h["admin"])

    def save(**data):
        return staff.patch("/api/v1/hotel/settings/", data, format="json")
    assert save(booking_payment_options=["full"]).status_code == 400  # online payments are off
    assert save(booking_payment_options=["bitcoin"]).status_code == 400
    assert save(booking_payment_options=["pay_at_hotel"]).status_code == 200
    assert save(booking_payment_options=["deposit"], online_payments_enabled=True).status_code == 400  # deposit 100%
    r = save(booking_payment_options=["deposit"], online_payments_enabled=True, deposit_percent="25")
    assert r.status_code == 200, r.content
    assert r.json()["booking_payment_options"] == ["deposit"]
    assert save(online_payments_enabled=False).status_code == 400  # would leave an option that cannot work
    assert save(booking_payment_options=[]).status_code == 200
    assert api(h["cust"]).patch("/api/v1/hotel/settings/", {}, format="json").status_code == 403
