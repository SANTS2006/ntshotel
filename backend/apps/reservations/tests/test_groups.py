"""Group bookings: several rooms, one rooming list, one payment shared out; nothing crosses hotels."""
from decimal import Decimal

import pytest

from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.payments.models import Payment
from apps.reports.tests.test_phase10 import D, _c, api, hotel  # noqa: F401  (fixtures)
from apps.reservations.models import GroupBooking, Guest, Reservation

pytestmark = pytest.mark.django_db


def body(h, rooms=(0, 1), **extra):
    return {"name": "Kamara family", "organiser": str(h["guest"].pk), "check_in": str(D(0)), "check_out": str(D(2)),
            "rooms": [{"room": str(h["rooms"][i].pk), **({"guest_name": "=SUM(2)"} if i else {})} for i in rooms],
            **extra}


def make(h, **extra):
    r = api(h["admin"]).post("/api/v1/groups/", body(h, **extra), format="json")
    assert r.status_code == 201, r.content
    return r.json()


def test_group_books_each_room_and_lists_who_sleeps_where():
    h = hotel()
    g = make(h)
    assert g["rooms"] == 2 and len(g["rooming_list"]) == 2
    assert {r["guest_name"] for r in g["rooming_list"]} == {h["guest"].full_name, "=SUM(2)"}
    assert set(Reservation.objects.filter(group_id=g["id"]).values_list("source", flat=True)) == {"group"}
    csv = api(h["admin"]).get(f"/api/v1/groups/{g['id']}/rooming-list/").content.decode("utf-8-sig")
    assert "'=SUM(2)" in csv  # a spreadsheet must not run it
    member = g["rooming_list"][1]
    r = api(h["admin"]).post(f"/api/v1/groups/{g['id']}/assign-guest/",
                            {"reservation": member["reservation"], "guest_name": "Isata K"}, format="json")
    assert r.status_code == 200 and "Isata K" in {x["guest_name"] for x in r.json()["rooming_list"]}


def test_a_group_is_all_or_nothing():
    h = hotel()
    make(h, rooms=(1,))
    before = (GroupBooking.objects.count(), Reservation.objects.count(), Guest.objects.count())
    r = api(h["admin"]).post("/api/v1/groups/", body(h, rooms=(0, 1)), format="json")
    assert r.status_code == 409, r.content
    assert (GroupBooking.objects.count(), Reservation.objects.count(), Guest.objects.count()) == before


def test_one_payment_is_shared_between_rooms_and_is_not_taken_twice():
    h = hotel()
    open_till(h["admin"])
    g = make(h)
    first, second = [Decimal(r["total"]) for r in g["rooming_list"]]
    url = f"/api/v1/groups/{g['id']}/payments/"
    pay = {"amount": str(first + 10), "method": "cash", "idempotency_key": "k1"}
    r = api(h["admin"]).post(url, pay, format="json")
    assert r.status_code == 201, r.content
    assert [Decimal(x["paid"]) for x in r.json()["rooming_list"]] == [first, Decimal(10)]
    assert Decimal(r.json()["owed"]) == second - 10
    assert api(h["admin"]).post(url, pay, format="json").status_code == 200
    assert Payment.objects.count() == 2
    assert api(h["admin"]).post(url, {**pay, "amount": "1"}, format="json").status_code == 400
    too_much = {"amount": str(second), "method": "cash", "idempotency_key": "k2"}
    assert api(h["admin"]).post(url, too_much, format="json").status_code == 400
    assert Payment.objects.count() == 2


def test_cancel_leaves_checked_in_rooms():
    h = hotel()
    open_till(h["admin"])
    g = make(h)
    stay = Reservation.objects.get(pk=g["rooming_list"][0]["reservation"])
    fd.check_in(stay, user=h["admin"])
    r = api(h["admin"]).post(f"/api/v1/groups/{g['id']}/cancel/", {"reason": "plans changed"}, format="json")
    assert r.status_code == 200, r.content
    assert sorted(x["status"] for x in r.json()["rooming_list"]) == ["cancelled", "checked_in"]
    assert r.json()["rooms"] == 1


def test_another_hotel_cannot_see_or_use_a_group():
    a, b = hotel(), hotel("Hotel B", "hotel-b", "b@b.test")
    g = make(a)
    them = api(b["admin"])
    assert them.get("/api/v1/groups/").json()["results"] == []
    assert them.get(f"/api/v1/groups/{g['id']}/").status_code == 404
    assert them.get(f"/api/v1/groups/{g['id']}/rooming-list/").status_code == 404
    assert them.post(f"/api/v1/groups/{g['id']}/cancel/", {}, format="json").status_code == 404
    # nor book our rooms or name our guest
    assert them.post("/api/v1/groups/", body(a), format="json").status_code == 400
    assert them.post("/api/v1/groups/", body(b, organiser=str(a["guest"].pk)), format="json").status_code == 400
