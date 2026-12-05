from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.frontdesk import services as fd
from apps.operations import services as ops
from apps.operations.models import HousekeepingTask, QRCode, Service, ServiceRequest
from apps.reservations import services as rs
from apps.reservations.models import Guest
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
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Jane Secret")

    def staff(email, role, branch=None):
        return User.objects.create_user(email, PW, tenant=t, branch=branch, role=t.roles.get(code=role))
    return dict(t=t, admin=admin, main=main, room=room, guest=guest, staff=staff)


def stay(h, ci=0, co=1):
    res = rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["room"]}],
                                check_in=D(ci), check_out=D(co), adults=1, source="walk_in")
    return fd.check_in(res, user=h["admin"])


def room_status(h):
    return Room.objects.get(pk=h["room"].pk).status


def test_checkout_creates_task_and_room_sells_only_after_inspection(h):
    res = stay(h)
    fd.record_payment(res.folio, Decimal("100"), "cash", user=h["admin"])
    fd.check_out(res, user=h["admin"])
    task = HousekeepingTask.objects.get(room=h["room"])
    assert task.status == "pending" and room_status(h) == "dirty"
    maid = h["staff"]("hk@a.test", "housekeeping_staff")
    other = h["staff"]("hk2@a.test", "housekeeping_staff")
    boss = h["staff"]("boss@a.test", "housekeeping_manager")
    assert api(maid).get("/api/v1/housekeeping/").data["count"] == 0          # not assigned yet
    assert api(boss).post(f"/api/v1/housekeeping/{task.id}/assign/", {"assignee": str(maid.id)}).status_code == 200
    assert api(maid).get("/api/v1/housekeeping/").data["count"] == 1
    assert api(other).post(f"/api/v1/housekeeping/{task.id}/start/").status_code == 404
    assert api(maid).post(f"/api/v1/housekeeping/{task.id}/start/").status_code == 200
    assert room_status(h) == "cleaning"
    assert api(maid).post(f"/api/v1/housekeeping/{task.id}/complete/", {}).status_code == 200
    assert room_status(h) == "cleaning"                                        # awaiting inspection
    assert api(maid).post(f"/api/v1/housekeeping/{task.id}/inspect/", {"passed": True}).status_code == 403
    assert api(boss).post(f"/api/v1/housekeeping/{task.id}/inspect/", {"passed": False}).status_code == 200
    assert room_status(h) == "dirty"
    task.refresh_from_db()
    ops.start_task(task, user=maid)
    ops.complete_cleaning(task, user=maid)
    ops.inspect_task(task, True, user=boss)
    assert room_status(h) == "available"


def test_one_open_task_per_room_and_assignee_role_checked(h):
    a = ops.ensure_task(h["room"])
    assert ops.ensure_task(h["room"]).pk == a.pk
    with pytest.raises(ops.BookingError):
        ops.assign_task(a, h["staff"]("c@a.test", "cashier"), user=h["admin"])
    _, foreign = make_hotel("Hotel B", "hotel-b", "b@b.test")
    with pytest.raises(ops.BookingError):
        ops.assign_task(a, foreign, user=h["admin"])


def test_critical_fault_blocks_sales_until_closed(h):
    rec = h["staff"]("r@a.test", "receptionist")
    r = api(rec).post("/api/v1/maintenance/", {"room": str(h["room"].id), "category": "plumbing",
                                               "description": "burst pipe", "priority": "critical"})
    assert r.status_code == 201, r.data
    assert room_status(h) == "maintenance"
    with pytest.raises(rs.AvailabilityConflict):
        stay(h, 5, 6)
    assert api(rec).post(f"/api/v1/maintenance/{r.data['id']}/close/", {"resolution": "x"}).status_code == 403
    tech = h["staff"]("t@a.test", "maintenance_staff")
    boss = h["staff"]("mm@a.test", "maintenance_manager")
    assert api(boss).post(f"/api/v1/maintenance/{r.data['id']}/update/", {"assignee": str(tech.id)}).status_code == 200
    done = api(tech).post(f"/api/v1/maintenance/{r.data['id']}/close/", {"resolution": "fixed", "cost": "25.00"})
    assert done.status_code == 200 and done.data["status"] == "completed"
    assert room_status(h) == "dirty" and HousekeepingTask.objects.filter(room=h["room"], status="pending").exists()
    private, _ = rs.available_inventory(tenant=h["t"], check_in=D(5), check_out=D(6))
    assert h["room"] in private


def test_fault_in_occupied_room_blocks_future_dates_and_second_fault_keeps_block(h):
    stay(h)
    a = ops.report_fault(tenant=h["t"], branch=h["main"], user=h["admin"], category="electrical", description="x",
                         room=h["room"], priority="critical")
    b = ops.report_fault(tenant=h["t"], branch=h["main"], user=h["admin"], category="internet", description="y",
                         room=h["room"], priority="critical")
    assert room_status(h) == "occupied"
    private, _ = rs.available_inventory(tenant=h["t"], check_in=D(10), check_out=D(11))
    assert h["room"] not in private
    ops.close_ticket(a, user=h["admin"], resolution="ok")
    private, _ = rs.available_inventory(tenant=h["t"], check_in=D(10), check_out=D(11))
    assert h["room"] not in private                                              # b still open
    ops.close_ticket(b, user=h["admin"], resolution="ok")
    private, _ = rs.available_inventory(tenant=h["t"], check_in=D(10), check_out=D(11))
    assert h["room"] in private


def test_qr_portal_requires_booking_reference_to_order_and_leaks_nothing(h):
    res = stay(h)
    cola = Service.objects.create(tenant=h["t"], name="Cola", category="food", price="3.00")
    qr = QRCode.objects.create(tenant=h["t"], branch=h["main"], kind="room", room=h["room"], label="Room 1")
    c = api()
    info = c.get(f"/api/v1/public/qr/{qr.token}/")
    assert info.status_code == 200
    assert "Jane" not in str(info.data) and res.reference not in str(info.data)
    url = f"/api/v1/public/qr/{qr.token}/requests/"
    assert c.post(url, {"kind": "housekeeping", "notes": "towels"}, format="json").status_code == 201
    order = {"kind": "order", "items": [{"service": str(cola.id), "quantity": 2}]}
    assert c.post(url, order, format="json").status_code == 403
    assert c.post(url, {**order, "booking_reference": "BK-WRONG000"}, format="json").status_code == 403
    ok = c.post(url, {**order, "booking_reference": res.reference}, format="json")
    assert ok.status_code == 201 and set(ok.data) == {"id", "status"}
    obj = ServiceRequest.objects.get(pk=ok.data["id"])
    assert obj.total == Decimal("6.00")
    for s in ("accepted", "completed"):
        ops.advance_request(obj, s, user=h["admin"])
    assert res.folio.balance == Decimal("106.00")
    with pytest.raises(ops.BookingError):
        ops.advance_request(obj, "completed", user=h["admin"])                   # charged once only
    qr.is_active = False
    qr.save()
    assert c.get(f"/api/v1/public/qr/{qr.token}/").status_code == 404


def test_operations_tenant_isolation_and_printable_qr(h):
    admin = api(h["admin"])
    r = admin.post("/api/v1/qr-codes/", {"kind": "room", "room": str(h["room"].id), "label": "Room 1"})
    assert r.status_code == 201, r.data
    pdf = admin.get(f"/api/v1/qr-codes/{r.data['id']}/printable/")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    task = ops.ensure_task(h["room"])
    cola = Service.objects.create(tenant=h["t"], name="Cola", price="3.00")
    _, b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    other = api(b)
    assert other.get("/api/v1/housekeeping/").data["count"] == 0
    assert other.post(f"/api/v1/housekeeping/{task.id}/start/").status_code == 404
    assert other.get(f"/api/v1/services/{cola.id}/").status_code == 404
    assert other.get(f"/api/v1/qr-codes/{r.data['id']}/printable/").status_code == 404
    assert other.post("/api/v1/maintenance/", {"room": str(h["room"].id), "category": "other", "description": "x"}).status_code == 400
    assert other.post("/api/v1/service-requests/", {"room": str(h["room"].id), "kind": "reception"}, format="json").status_code == 404
