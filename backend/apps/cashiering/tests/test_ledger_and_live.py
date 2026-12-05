from datetime import date, timedelta
from decimal import Decimal

import pytest
from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.cashiering import services as till
from apps.cashiering.models import SalePayment
from apps.events import services as ev
from apps.events.models import Venue
from apps.guestcare.models import Notification
from apps.guestcare.services import notify_user
from apps.restaurant.models import MenuItem, Order
from apps.tenants.models import Branch
from config.asgi import application

pytestmark = pytest.mark.django_db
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
    t.settings = {**t.settings, "restaurant_enabled": True}
    t.save()
    main = Branch.objects.get(tenant=t, is_main=True)
    item = MenuItem.objects.create(tenant=t, category="Mains", name="Rice", price="10.00")

    def staff(email, role):
        return User.objects.create_user(email, PW, tenant=t, branch=main, role=t.roles.get(code=role))
    return dict(t=t, admin=admin, main=main, item=item, staff=staff)


def open_shift(user, amount="0", **extra):
    r = api(user).post("/api/v1/shifts/", {"opening_balance": amount, **extra})
    assert r.status_code == 201, r.data
    return r.data["id"]


def order(h, user, qty=2):
    r = api(user).post("/api/v1/orders/", {"items": [{"item": str(h["item"].id), "quantity": qty}]}, format="json")
    assert r.status_code == 201, r.data
    return r.data["id"]


def expected(user):
    return str(till.totals(user.shifts.get(status="open"))["expected"])


def test_cash_needs_an_open_shift_and_receptionists_can_open_one(h):
    desk = h["staff"]("r@a.test", "receptionist")
    oid = order(h, desk)
    url = f"/api/v1/orders/{oid}/pay/"
    r = api(desk).post(url, {"method": "cash"})
    assert r.status_code == 400 and "shift" in r.data["error"]["detail"]
    assert not SalePayment.objects.exists()
    assert api(desk).post(url, {"method": "mobile_money", "reference": "M1"}).status_code == 200   # no till needed
    open_shift(desk)
    assert api(desk).post(f"/api/v1/orders/{order(h, desk)}/pay/", {"method": "cash"}).status_code == 200


def test_restaurant_receipt_reversal_and_refund(h):
    cashier = h["staff"]("c@a.test", "cashier")
    waiter = h["staff"]("w@a.test", "restaurant_staff")
    owner = h["admin"]
    shift = open_shift(cashier, "5.00")
    oid = order(h, waiter)
    paid = api(cashier).post(f"/api/v1/orders/{oid}/pay/", {"method": "cash"})
    assert paid.status_code == 200 and paid.data["settlement"] == "paid"
    entry = paid.data["payments"][0]
    base = f"/api/v1/sale-payments/{entry['id']}/"
    pdf = api(cashier).get(base + "receipt/")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert expected(cashier) == "25.00"
    assert api(cashier).post(base + "reverse/", {"reason": "x"}).status_code == 403
    assert api(waiter).get(base).status_code == 403

    # reversal: mistaken entry, taken out of the shift that recorded it
    assert api(owner).post(base + "reverse/", {"reason": "wrong order"}).status_code == 201
    assert expected(cashier) == "5.00"
    assert api(owner).post(base + "reverse/", {"reason": "again"}).status_code == 400
    assert api(owner).post(base + "refund/", {"amount": "1", "reason": "x"}).status_code == 400
    assert Order.objects.get(pk=oid).settlement == "unpaid"

    # refund: money handed back from the refunder's own drawer
    second = api(cashier).post(f"/api/v1/orders/{oid}/pay/", {"method": "cash"}).data["payments"]
    entry = next(e for e in second if e["entry"] == "payment" and e["id"] != entry["id"])
    base = f"/api/v1/sale-payments/{entry['id']}/"
    assert api(owner).post(base + "refund/", {"amount": "8", "reason": "cold food"}).status_code == 400   # no shift
    open_shift(owner, "50.00", branch=str(h["main"].id))
    assert api(owner).post(base + "refund/", {"amount": "21", "reason": "x"}).status_code == 400
    assert api(owner).post(base + "refund/", {"amount": "8", "reason": "cold food"}).status_code == 201
    assert expected(owner) == "42.00" and expected(cashier) == "25.00"
    assert api(owner).post(base + "reverse/", {"reason": "x"}).status_code == 400
    assert Order.objects.get(pk=oid).settlement == "partially_refunded"
    assert api(cashier).post(f"/api/v1/orders/{oid}/pay/", {"method": "cash"}).status_code == 400

    # after the shift closes, a cash payment can only be refunded, not reversed
    third = api(cashier).post(f"/api/v1/orders/{order(h, waiter)}/pay/", {"method": "cash"}).data["payments"][0]
    assert api(cashier).post(f"/api/v1/shifts/{shift}/close/", {"actual_balance": "45"}).status_code == 200
    r = api(owner).post(f"/api/v1/sale-payments/{third['id']}/reverse/", {"reason": "x"})
    assert r.status_code == 400 and "refund" in r.data["error"]["detail"].lower()
    with pytest.raises(PermissionError):
        SalePayment.objects.first().delete()

    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).get(base).status_code == 404
    assert api(other).post(base + "refund/", {"amount": "1", "reason": "x"}).status_code == 404


def test_event_refund_restores_balance_even_after_cancellation(h):
    venue = Venue.objects.create(tenant=h["t"], branch=h["main"], name="Hall", capacity=50, price_per_day="300.00")
    day = date.today() + timedelta(days=9)
    booking = ev.book_venue(venue=venue, title="Gala", client_name="K", client_email="k@x.test", start_date=day,
                            end_date=day, guests=10)
    ev.record_event_payment(booking, amount=Decimal("100"), method="bank_transfer", reference="B1", user=h["admin"])
    assert booking.balance == Decimal("200.00")
    ev.set_status(booking, "cancelled", user=h["admin"])
    entry = booking.ledger.get()
    r = api(h["admin"]).post(f"/api/v1/sale-payments/{entry.id}/refund/", {"amount": "100", "reason": "cancelled", "reference": "B2"})
    assert r.status_code == 201, r.data
    booking = type(booking).objects.get(pk=booking.pk)
    assert booking.paid == 0 and booking.balance == Decimal("300.00")


def test_operational_events_notify_the_right_people_and_not_the_actor(h):
    waiter = h["staff"]("w@a.test", "restaurant_staff")
    chef = h["staff"]("k@a.test", "kitchen_staff")
    maid = h["staff"]("hk@a.test", "housekeeping_staff")
    oid = order(h, waiter)
    assert Notification.objects.filter(user=chef, kind="order_placed").count() == 1
    assert not Notification.objects.filter(user__in=[waiter, maid]).exists()
    for status in ("preparing", "ready"):
        api(chef).post(f"/api/v1/orders/{oid}/set-status/", {"status": status})
    assert Notification.objects.filter(user=waiter, kind="order_ready").count() == 1
    assert api(waiter).get("/api/v1/notifications/unread-count/").data == {"unread": 1}
    assert api(waiter).post("/api/v1/notifications/read-all/").data == {"updated": 1}
    assert api(waiter).get("/api/v1/notifications/unread-count/").data == {"unread": 0}


@pytest.mark.django_db(transaction=True)
def test_live_push_reaches_only_its_owner_and_tickets_work_once(h, django_capture_on_commit_callbacks):
    a = h["staff"]("w@a.test", "restaurant_staff")
    b = h["staff"]("k@a.test", "kitchen_staff")
    ticket = lambda u: api(u).post("/api/v1/notifications/ws-ticket/").data["ticket"]  # noqa: E731
    ta, tb = ticket(a), ticket(b)

    async def scenario():
        for bad in ("", "?ticket=nope"):
            refused = WebsocketCommunicator(application, f"/ws/notifications/{bad}")
            assert (await refused.connect())[0] is False
        ca = WebsocketCommunicator(application, f"/ws/notifications/?ticket={ta}")
        cb = WebsocketCommunicator(application, f"/ws/notifications/?ticket={tb}")
        assert (await ca.connect())[0] and (await cb.connect())[0]
        replay = WebsocketCommunicator(application, f"/ws/notifications/?ticket={ta}")
        assert (await replay.connect())[0] is False
        await database_sync_to_async(notify_user)(a, "order_ready", "Order ready")
        message = await ca.receive_json_from(timeout=5)
        assert message["title"] == "Order ready" and message["kind"] == "order_ready"
        assert await cb.receive_nothing(timeout=0.3)
        await database_sync_to_async(User.objects.filter(pk=a.pk).update)(is_active=False)
        a.is_active = True  # stale object, as a concurrent request would hold
        await database_sync_to_async(notify_user)(a, "order_ready", "Second")
        closed = await ca.receive_output(timeout=5)
        assert closed["type"] == "websocket.close"
        await cb.disconnect()

    async_to_sync(scenario)()
