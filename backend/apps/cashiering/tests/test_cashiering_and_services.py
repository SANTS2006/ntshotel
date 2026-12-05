from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.cashiering.models import CashierShift
from apps.cashiering.testing import open_till
from apps.events import services as ev
from apps.events.models import Venue
from apps.frontdesk import services as fd
from apps.guestcare.models import Notification
from apps.payments import services as pay
from apps.reservations import services as rs
from apps.reservations.models import Guest
from apps.restaurant.models import MenuItem
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db
D = lambda n: date.today() + timedelta(days=n)  # noqa: E731
PW = "Pw-Strong-123!"


@pytest.fixture(autouse=True)
def _c():
    cache.clear()


def api(u=None):
    c = APIClient()
    if u:
        c.force_authenticate(u)
    return c


@pytest.fixture
def h():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price="100.00")
    room = Room.objects.create(tenant=t, branch=main, category=cat, number="1")
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Jane Doe")

    def staff(email, role):
        return User.objects.create_user(email, PW, tenant=t, branch=main, role=t.roles.get(code=role))
    return dict(t=t, admin=admin, main=main, room=room, guest=guest, staff=staff)


def stay(h):
    res = rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["room"]}],
                                check_in=D(0), check_out=D(1), adults=1, source="walk_in")
    return fd.check_in(res, user=h["admin"])


def meal(h, user, **extra):
    h["t"].settings = {**h["t"].settings, "restaurant_enabled": True}
    h["t"].save()
    user.tenant.refresh_from_db()
    item, _ = MenuItem.objects.get_or_create(tenant=h["t"], name="Rice", defaults={"category": "Mains", "price": "8.00"})
    r = api(user).post("/api/v1/orders/", {"items": [{"item": str(item.id), "quantity": 2}], **extra}, format="json")
    assert r.status_code == 201, r.data
    return r.data


def venue(h):
    return Venue.objects.create(tenant=h["t"], branch=h["main"], name="Hall", capacity=100, price_per_day="500.00")


def book(v, start, end, **kw):
    return ev.book_venue(venue=v, title="Wedding", client_name="K", start_date=D(start), end_date=D(end), guests=50, **kw)


def test_shift_totals_discrepancy_privacy_and_approval(h):
    cashier = h["staff"]("c@a.test", "cashier")
    other = h["staff"]("c2@a.test", "cashier")
    boss = h["staff"]("bm@a.test", "branch_manager")
    c = api(cashier)
    r = c.post("/api/v1/shifts/", {"opening_balance": "50.00"})
    assert r.status_code == 201, r.data
    url = f"/api/v1/shifts/{r.data['id']}/"
    assert c.post("/api/v1/shifts/", {"opening_balance": "0"}).status_code == 400          # one open shift

    res = stay(h)
    open_till(other)
    pay.record_manual_payment(res, Decimal("40"), "cash", user=cashier)
    pay.record_manual_payment(res, Decimal("10"), "cash", user=other)                         # not this drawer
    pay.record_manual_payment(res, Decimal("5"), "card", user=cashier, external_reference="T1")        # not cash
    order = meal(h, h["staff"]("w@a.test", "restaurant_staff"))
    assert c.post(f"/api/v1/orders/{order['id']}/pay/", {"method": "cash"}).status_code == 200
    ev.record_event_payment(book(venue(h), 5, 5), amount=Decimal("100"), method="cash", user=cashier)

    assert c.post(url + "movements/", {"kind": "expense", "amount": "6.00", "reason": "soap"}).status_code == 200
    assert c.post(url + "movements/", {"kind": "refund", "amount": "9999", "reason": "x"}).status_code == 400
    assert c.get(url).data["live_totals"]["expected"] == "200.00"                          # 50+40+16+100-6

    assert api(other).get(url).status_code == 404
    assert api(other).get("/api/v1/shifts/").data["count"] == 1                             # only their own
    assert api(boss).post(url + "close/", {"actual_balance": "0"}).status_code == 400       # only its owner
    assert api(boss).post(url + "approve/").status_code == 400                              # still open
    done = c.post(url + "close/", {"actual_balance": "195.00"})
    assert done.status_code == 200 and Decimal(done.data["discrepancy"]) == Decimal("-5.00")
    assert c.post(url + "movements/", {"kind": "expense", "amount": "1", "reason": "x"}).status_code == 400
    assert c.post(url + "approve/").status_code == 403
    assert api(boss).post(url + "approve/").status_code == 200
    assert CashierShift.objects.get(pk=r.data["id"]).approved_by == boss


def test_restaurant_orders_menu_prices_folio_charge_and_permissions(h):
    waiter = h["staff"]("w@a.test", "restaurant_staff")
    item = MenuItem.objects.create(tenant=h["t"], category="Mains", name="Rice", price="8.00")
    body = {"items": [{"item": str(item.id), "quantity": 2}]}
    assert api(waiter).post("/api/v1/orders/", body, format="json").status_code == 400      # module disabled
    res = stay(h)
    order = meal(h, waiter, room=str(h["room"].id))
    assert order["total"] == "16.00"
    url = f"/api/v1/orders/{order['id']}/"
    assert api(waiter).post(url + "set-status/", {"status": "served"}).status_code == 400   # no skipping kitchen
    assert api(waiter).post(url + "set-status/", {"status": "preparing"}).status_code == 200
    assert api(waiter).post(url + "pay/", {"method": "cash"}).status_code == 403
    assert api(waiter).post(url + "charge-to-room/").status_code == 200
    assert res.folio.balance == Decimal("116.00")
    assert api(waiter).post(url + "charge-to-room/").status_code == 400                     # once only
    assert api(waiter).post(url + "set-status/", {"status": "cancelled"}).status_code == 400
    assert api(waiter).post("/api/v1/menu/", {"category": "x", "name": "y", "price": "1"}).status_code == 403

    _, b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(b).get(url).status_code == 404
    assert api(b).get("/api/v1/menu/").data["count"] == 0
    b.tenant.settings = {"restaurant_enabled": True}
    b.tenant.save()
    branch_b = Branch.objects.get(tenant=b.tenant, is_main=True)
    r = api(b).post("/api/v1/orders/", {**body, "branch": str(branch_b.id)}, format="json")
    assert r.status_code == 404                                                             # foreign menu item


def test_venue_cannot_be_double_booked_and_payment_capped(h):
    open_till(h["admin"])
    v = venue(h)
    first = book(v, 10, 11)
    assert first.amount == Decimal("1000.00")
    with pytest.raises(ev.AvailabilityConflict):
        book(v, 11, 12)
    with pytest.raises(ev.BookingError):
        ev.record_event_payment(first, amount=Decimal("1001"), method="cash", user=h["admin"])
    ev.set_status(first, "cancelled", user=h["admin"])
    assert book(v, 11, 12).status == "tentative"


def test_public_inquiry_notifies_only_that_hotels_event_staff(h):
    manager = h["staff"]("em@a.test", "event_manager")
    maid = h["staff"]("hk@a.test", "housekeeping_staff")
    _, b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    body = {"name": "K", "email": "k@x.test", "phone": "+232 76 000000", "event_type": "Wedding",
            "expected_date": D(30).isoformat(), "expected_guests": 80}
    r = api().post("/api/v1/public/hotels/hotel-a/event-inquiries/", body, format="json")
    assert r.status_code == 201, r.data
    assert Notification.objects.filter(user=manager).count() == 1
    assert not Notification.objects.filter(user__in=[maid, b]).exists()
    n = Notification.objects.get(user=manager)
    assert api(maid).post(f"/api/v1/notifications/{n.id}/read/").status_code == 404
    assert api(manager).post(f"/api/v1/notifications/{n.id}/read/").status_code == 200
    assert api(b).get("/api/v1/event-inquiries/").data["count"] == 0
    hall = venue(h)
    assert api(b).get(f"/api/v1/venues/{hall.id}/").status_code == 404
    foreign = api(b).post("/api/v1/events/", {"venue": str(hall.id), "title": "x", "client_name": "x",
                                              "start_date": D(1).isoformat(), "end_date": D(1).isoformat(), "guests": 1})
    assert foreign.status_code == 400


def test_lost_items_and_complaints(h):
    maid = h["staff"]("hk@a.test", "housekeeping_staff")
    desk = h["staff"]("r@a.test", "receptionist")
    r = api(maid).post("/api/v1/lost-items/", {"description": "Watch", "location_found": "Room 1"})
    assert r.status_code == 201, r.data
    url = f"/api/v1/lost-items/{r.data['id']}/update/"
    assert api(maid).post(url, {"status": "disposed"}).status_code == 403
    assert api(desk).post(url, {"status": "returned"}).status_code == 400                   # needs a claimant
    assert api(desk).post(url, {"status": "returned", "claimant_name": "Jane"}).status_code == 200
    assert api(desk).post(url, {"status": "disposed"}).status_code == 400

    res = stay(h)
    mine = User.objects.create_user("jane@x.test", PW, tenant=h["t"], is_customer=True, email_verified=True)
    stranger = User.objects.create_user("eve@x.test", PW, tenant=h["t"], is_customer=True, email_verified=True)
    h["guest"].user = mine
    h["guest"].save()
    body = {"category": "noise", "description": "loud", "reservation": str(res.id)}
    assert api(stranger).post("/api/v1/my/complaints/", body).status_code == 404
    made = api(mine).post("/api/v1/my/complaints/", body)
    assert made.status_code == 201, made.data
    assert api(stranger).get("/api/v1/my/complaints/").data == []
    assert api(mine).get("/api/v1/complaints/").status_code == 403
    url = f"/api/v1/complaints/{made.data['id']}/update/"
    assert api(desk).post(url, {"resolve": True}).status_code == 400                        # needs a response
    assert api(desk).post(url, {"resolve": True, "response": "Moved"}).status_code == 200
