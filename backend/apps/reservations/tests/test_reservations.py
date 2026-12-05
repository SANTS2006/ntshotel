from datetime import date, timedelta

import pytest
from django.db import connection
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.reservations import services
from apps.reservations.models import BookingActivity, Guest, Reservation
from apps.rooms.models import Bed, Room, RoomBlock, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db

D = lambda n: date.today() + timedelta(days=n)  # noqa: E731


def client(user=None):
    c = APIClient()
    if user:
        c.force_authenticate(user)
    return c


@pytest.fixture
def hotel():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Standard", base_price="100.00")
    r1 = Room.objects.create(tenant=t, branch=main, category=cat, number="101", max_adults=2, max_children=1)
    r2 = Room.objects.create(tenant=t, branch=main, category=cat, number="102", max_adults=2)
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Jane Guest", email="j@g.test")
    t.settings = {**t.settings, "tax_rate_percent": 10}
    t.save()
    return dict(t=t, admin=admin, main=main, cat=cat, r1=r1, r2=r2, guest=guest)


def book(h, room, ci, co, adults=1, **kw):
    return services.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": room}],
                                       check_in=D(ci), check_out=D(co), adults=adults, source="walk_in", **kw)


def test_pricing_server_side_with_tax(hotel):
    res = book(hotel, hotel["r1"], 1, 4)  # 3 nights
    assert (res.subtotal, res.tax_amount, res.total) == (300, 30, 330)
    assert res.status == "confirmed" and res.reference.startswith("BK-")
    assert BookingActivity.objects.filter(reservation=res, action="created").count() == 1


def test_overlap_rejected_but_back_to_back_allowed(hotel):
    book(hotel, hotel["r1"], 1, 4)
    for ci, co in [(1, 4), (2, 3), (0, 2), (3, 6), (0, 10)]:
        with pytest.raises(services.AvailabilityConflict):
            book(hotel, hotel["r1"], ci, co)
    book(hotel, hotel["r1"], 4, 6)   # starts on previous check-out day
    book(hotel, hotel["r1"], -3 + 1, 1)  # ends on next check-in day
    book(hotel, hotel["r2"], 1, 4)   # other room is free


def test_cancel_frees_inventory_and_records_history(hotel):
    res = book(hotel, hotel["r1"], 1, 4)
    services.cancel_reservation(res, user=hotel["admin"], reason="changed plans")
    res.refresh_from_db()
    assert res.status == "cancelled"
    book(hotel, hotel["r1"], 1, 4)
    assert list(res.activities.values_list("action", flat=True)) == ["created", "cancelled"]
    with pytest.raises(services.BookingError):
        services.cancel_reservation(res)  # already cancelled


def test_activity_is_immutable(hotel):
    res = book(hotel, hotel["r1"], 1, 2)
    a = res.activities.first()
    a.note = "tamper"
    with pytest.raises(PermissionError):
        a.save()
    with pytest.raises(PermissionError):
        a.delete()


def test_blocks_and_status_make_room_unavailable(hotel):
    RoomBlock.objects.create(tenant=hotel["t"], branch=hotel["main"], room=hotel["r1"], kind="maintenance",
                             start_date=D(2), end_date=D(3))
    with pytest.raises(services.AvailabilityConflict):
        book(hotel, hotel["r1"], 1, 4)
    book(hotel, hotel["r1"], 4, 6)
    hotel["r2"].status = "out_of_service"
    hotel["r2"].save()
    with pytest.raises(services.AvailabilityConflict):
        book(hotel, hotel["r2"], 1, 2)


def test_validation_rules(hotel):
    with pytest.raises(services.BookingError):
        book(hotel, hotel["r1"], 3, 3)
    with pytest.raises(services.BookingError):
        book(hotel, hotel["r1"], 1, 2, adults=5)  # over capacity
    with pytest.raises(services.BookingError):
        services.create_reservation(tenant=hotel["t"], branch=hotel["main"], guest=hotel["guest"], items=[],
                                    check_in=D(1), check_out=D(2), adults=1, source="walk_in")
    with pytest.raises(services.BookingError):
        book(hotel, hotel["r1"], 1, 500)


def test_online_hold_expires_and_releases_room(hotel):
    res = book(hotel, hotel["r1"], 1, 3, online=True)
    assert res.status == "awaiting_payment" and res.hold_expires_at
    with pytest.raises(services.AvailabilityConflict):
        book(hotel, hotel["r1"], 1, 3)
    Reservation.objects.filter(pk=res.pk).update(hold_expires_at=res.created_at - timedelta(minutes=1))
    private, _ = services.available_inventory(tenant=hotel["t"], check_in=D(1), check_out=D(3))
    assert hotel["r1"] in private                  # lapsed hold no longer blocks search
    book(hotel, hotel["r1"], 1, 3)                 # and can be booked; stale hold is swept
    res.refresh_from_db()
    assert res.status == "expired"


def test_hostel_beds(hotel):
    h = hotel
    dorm_cat = RoomCategory.objects.create(tenant=h["t"], name="Dorm", base_price="15.00", is_shared=True)
    dorm = Room.objects.create(tenant=h["t"], branch=h["main"], category=dorm_cat, number="D1")
    b1, b2 = (Bed.objects.create(tenant=h["t"], branch=h["main"], room=dorm, label=x) for x in "AB")

    def bed_booking(bed):
        return services.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"],
                                           items=[{"room": dorm, "bed": bed}], check_in=D(1), check_out=D(3), adults=1, source="walk_in")
    bed_booking(b1)
    with pytest.raises(services.AvailabilityConflict):
        bed_booking(b1)
    bed_booking(b2)                                # other bed in same room is fine
    with pytest.raises(services.BookingError):     # shared room requires a bed
        services.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": dorm}],
                                    check_in=D(5), check_out=D(6), adults=1, source="walk_in")
    _, shared = services.available_inventory(tenant=h["t"], check_in=D(1), check_out=D(3))
    assert shared == []                            # all beds taken


def test_public_availability_endpoint(hotel):
    book(hotel, hotel["r1"], 1, 4)
    r = client().get("/api/v1/public/hotels/hotel-a/availability/", {"check_in": D(2).isoformat(), "check_out": D(3).isoformat()})
    assert r.status_code == 200
    assert [x["number"] for x in r.data["rooms"]] == ["102"]
    assert client().get("/api/v1/public/hotels/hotel-a/availability/", {"check_in": D(3).isoformat(), "check_out": D(2).isoformat()}).status_code == 400
    assert client().get("/api/v1/public/hotels/nope/availability/", {"check_in": D(2).isoformat(), "check_out": D(3).isoformat()}).status_code == 404


def test_api_walk_in_booking_conflict_and_isolation(hotel):
    h = hotel
    tb, ab = make_hotel("Hotel B", "hotel-b", "b@b.test")
    payload = {"guest": str(h["guest"].id), "items": [{"room": str(h["r1"].id)}], "check_in": D(1).isoformat(),
               "check_out": D(3).isoformat(), "adults": 1}
    r = client(h["admin"]).post("/api/v1/reservations/", payload, format="json")
    assert r.status_code == 201, r.data
    assert client(h["admin"]).post("/api/v1/reservations/", payload, format="json").status_code == 409
    # tenant B can't see, fetch, cancel, or book with tenant A's objects
    cb = client(ab)
    assert cb.get("/api/v1/reservations/").data["count"] == 0
    assert cb.get(f"/api/v1/reservations/{r.data['id']}/").status_code == 404
    assert cb.post(f"/api/v1/reservations/{r.data['id']}/cancel/").status_code == 404
    assert cb.post("/api/v1/reservations/", payload, format="json").status_code == 400
    assert cb.get("/api/v1/guests/").data["count"] == 0
    # client-supplied money fields are ignored
    r2 = client(h["admin"]).post("/api/v1/reservations/", {**payload, "items": [{"room": str(h["r2"].id)}], "total": "0.01", "status": "checked_out"}, format="json")
    assert r2.status_code == 201 and r2.data["total"] == "220.00" and r2.data["status"] == "confirmed"


def test_reservation_permissions_and_branch_isolation(hotel):
    h = hotel
    east = Branch.objects.create(tenant=h["t"], name="East", code="EAST")
    cat = h["cat"]
    east_room = Room.objects.create(tenant=h["t"], branch=east, category=cat, number="E1")
    res_east = services.create_reservation(tenant=h["t"], branch=east, guest=h["guest"], items=[{"room": east_room}],
                                           check_in=D(1), check_out=D(2), adults=1, source="walk_in")
    mgr = User.objects.create_user("m@a.test", "Pw-Strong-123!", tenant=h["t"], branch=h["main"], role=h["t"].roles.get(code="branch_manager"))
    assert client(mgr).get(f"/api/v1/reservations/{res_east.id}/").status_code == 404
    cashier = User.objects.create_user("c@a.test", "Pw-Strong-123!", tenant=h["t"], role=h["t"].roles.get(code="cashier"))
    assert client(cashier).get("/api/v1/reservations/").status_code == 200
    assert client(cashier).post(f"/api/v1/reservations/{res_east.id}/cancel/").status_code == 403
    hk = User.objects.create_user("h@a.test", "Pw-Strong-123!", tenant=h["t"], role=h["t"].roles.get(code="housekeeping_staff"))
    assert client(hk).get("/api/v1/reservations/").status_code == 403


@pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL row locks / exclusion constraint")
@pytest.mark.django_db(transaction=True)
def test_concurrent_bookings_only_one_wins(hotel):
    import threading
    results = []

    def attempt():
        try:
            book(hotel, hotel["r1"], 1, 3)
            results.append("ok")
        except services.AvailabilityConflict:
            results.append("conflict")
        finally:
            connection.close()
    threads = [threading.Thread(target=attempt) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1 and results.count("conflict") == 7
