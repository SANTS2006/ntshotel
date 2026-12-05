from datetime import date, timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.cashiering.testing import open_till
from apps.audit_logs.models import AuditLog
from apps.frontdesk import services
from apps.frontdesk.models import Folio, FolioLine
from apps.reservations import services as rs
from apps.reservations.models import Guest, Reservation
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db
D = lambda n: date.today() + timedelta(days=n)  # noqa: E731


def api(u):
    c = APIClient()
    c.force_authenticate(u)
    return c


@pytest.fixture
def h():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    t.settings = {**t.settings, "tax_rate_percent": 10, "late_checkout_fee": 20, "timezone": "UTC"}
    t.save()
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price="100.00")
    rooms = [Room.objects.create(tenant=t, branch=main, category=cat, number=str(n), max_adults=2) for n in (101, 102, 103)]
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Jane", email="j@x.test")
    return dict(t=t, admin=admin, main=main, rooms=rooms, guest=guest)


def booking(h, room, ci=0, co=2):
    return rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": room}],
                                 check_in=D(ci), check_out=D(co), adults=1, source="walk_in")


def test_check_in_creates_folio_and_occupies_room(h):
    res = booking(h, h["rooms"][0])
    res = services.check_in(res, user=h["admin"])
    room = Room.objects.get(pk=h["rooms"][0].pk)
    assert res.status == "checked_in" and res.actual_check_in and room.status == "occupied"
    folio = Folio.objects.get(reservation=res)
    kinds = list(folio.lines.values_list("kind", "amount"))
    assert kinds == [("room_charge", Decimal("200.00")), ("tax", Decimal("20.00"))]
    assert folio.balance == Decimal("220.00")
    assert list(res.activities.values_list("action", flat=True)) == ["created", "checked_in"]


def test_cannot_check_in_twice_early_or_into_unready_room(h):
    res = booking(h, h["rooms"][0])
    services.check_in(res, user=h["admin"])
    with pytest.raises(services.BookingError):
        services.check_in(res, user=h["admin"])
    future = booking(h, h["rooms"][1], ci=3, co=5)
    with pytest.raises(services.BookingError):
        services.check_in(future, user=h["admin"])      # early check-in disabled by default
    dirty = h["rooms"][2]
    dirty.status = "dirty"
    dirty.save()
    with pytest.raises(services.AvailabilityConflict):
        services.check_in(booking(h, dirty), user=h["admin"])   # housekeeping gate
    pending = rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["rooms"][1]}],
                                    check_in=D(0), check_out=D(1), adults=1, source="online", online=True)
    with pytest.raises(services.BookingError):
        services.check_in(pending, user=h["admin"])


def test_early_checkin_setting_and_room_reassignment(h):
    h["t"].settings = {**h["t"].settings, "early_checkin": True}
    h["t"].save()
    res = booking(h, h["rooms"][0], ci=1, co=3)
    alloc = res.allocations.get()
    services.check_in(res, user=h["admin"], assignments={str(alloc.pk): str(h["rooms"][1].pk)})
    assert Room.objects.get(pk=h["rooms"][1].pk).status == "occupied"
    assert Room.objects.get(pk=h["rooms"][0].pk).status == "available"
    # reassigning into an occupied room is refused
    res2 = booking(h, h["rooms"][2], ci=1, co=3)
    with pytest.raises(services.AvailabilityConflict):
        services.check_in(res2, user=h["admin"], assignments={str(res2.allocations.get().pk): str(h["rooms"][1].pk)})


def test_checkout_requires_settlement_then_marks_room_dirty(h):
    res = services.check_in(booking(h, h["rooms"][0], ci=-2, co=1), user=h["admin"])   # 3 nights, ends tomorrow
    folio = Folio.objects.get(reservation=res)
    with pytest.raises(services.BookingError, match="Outstanding"):
        services.check_out(res, user=h["admin"])
    line, created = services.record_payment(folio, Decimal("330.00"), "cash", user=h["admin"], idempotency_key="k1")
    assert created and folio.balance == 0
    res = services.check_out(res, user=h["admin"])
    assert res.status == "checked_out" and res.actual_check_out
    assert Room.objects.get(pk=h["rooms"][0].pk).status == "dirty"
    folio.refresh_from_db()
    assert folio.status == "closed"
    with pytest.raises(services.BookingError):
        services.post_line(folio, "service", "late", 5)           # closed folio
    # room can be sold again for future dates only after housekeeping; allocation inventory released
    assert not res.allocations.filter(is_active=True).exists()


def _checked_in_past_stay(h, ci, co):
    res = booking(h, h["rooms"][0], ci=ci, co=co)
    Reservation.objects.filter(pk=res.pk).update(status="checked_in")
    folio = Folio.objects.create(tenant=h["t"], branch=h["main"], reservation=res, currency="USD")
    services.post_line(folio, "room_charge", "Room", 100 * (co - ci))
    return res, folio


def test_overstay_is_charged_and_refusal_rolls_back(h):
    res, folio = _checked_in_past_stay(h, -5, -2)               # should have left 2 days ago
    with pytest.raises(services.BookingError, match="Outstanding"):
        services.check_out(res, user=h["admin"])
    assert not folio.lines.filter(kind="extra_night").exists()    # refused check-out leaves no partial charges
    services.record_payment(folio, Decimal("500"), "cash", user=h["admin"])   # 300 stay + 200 overstay
    services.check_out(res, user=h["admin"])
    assert folio.lines.filter(kind="extra_night", amount=Decimal("200.00")).count() == 1
    assert folio.balance == 0


def test_late_checkout_fee(h):
    h["t"].settings = {**h["t"].settings, "check_out_time": "00:00"}   # any time today is "late"
    h["t"].save()
    res, folio = _checked_in_past_stay(h, -2, 0)                       # checks out today
    services.record_payment(folio, Decimal("220"), "cash", user=h["admin"])
    services.check_out(res, user=h["admin"])
    assert folio.lines.filter(kind="late_checkout", amount=Decimal("20.00")).count() == 1


def test_idempotent_payment_and_reversal(h):
    res = services.check_in(booking(h, h["rooms"][0]), user=h["admin"])
    folio = Folio.objects.get(reservation=res)
    a, c1 = services.record_payment(folio, Decimal("50"), "cash", user=h["admin"], idempotency_key="abc")
    b, c2 = services.record_payment(folio, Decimal("50"), "cash", user=h["admin"], idempotency_key="abc")
    assert a.pk == b.pk and c1 and not c2
    assert Reservation.objects.get(pk=res.pk).amount_paid == Decimal("50.00")
    services.reverse_line(a, reason="typo", user=h["admin"])
    assert Reservation.objects.get(pk=res.pk).amount_paid == 0 and folio.balance == Decimal("220.00")
    with pytest.raises(services.BookingError):
        services.reverse_line(a, reason="again", user=h["admin"])
    with pytest.raises(PermissionError):
        a.amount = 1
        a.save()
    with pytest.raises(PermissionError):
        a.delete()


def test_extend_stay_conflict_and_charges(h):
    res = services.check_in(booking(h, h["rooms"][0], ci=0, co=2), user=h["admin"])
    booking(h, h["rooms"][0], ci=3, co=5)                          # next guest arrives day 3
    with pytest.raises(services.AvailabilityConflict):
        services.extend_stay(res, D(4), user=h["admin"])
    services.extend_stay(res, D(3), user=h["admin"])                # exactly up to next arrival
    res.refresh_from_db()
    assert res.check_out == D(3) and res.total == Decimal("330.00")
    assert Folio.objects.get(reservation=res).balance == Decimal("330.00")


def test_transfer_room(h):
    res = services.check_in(booking(h, h["rooms"][0]), user=h["admin"])
    services.transfer_room(res, res.allocations.get().pk, h["rooms"][1].pk, user=h["admin"])
    assert Room.objects.get(pk=h["rooms"][0].pk).status == "dirty"
    assert Room.objects.get(pk=h["rooms"][1].pk).status == "occupied"
    with pytest.raises(services.AvailabilityConflict):              # target occupied now
        services.transfer_room(res, res.allocations.get().pk, h["rooms"][1].pk, user=h["admin"])


def test_api_flow_permissions_and_isolation(h):
    res = booking(h, h["rooms"][0])
    admin = api(h["admin"])
    r = admin.post(f"/api/v1/stays/{res.id}/check-in/", {}, format="json")
    assert r.status_code == 200 and r.data["status"] == "checked_in"
    folio = Folio.objects.get(reservation=res)
    # cashier: can view and record payments, cannot check-in/out, charge, or reverse
    till = User.objects.create_user("c@a.test", "Pw-Strong-123!", tenant=h["t"], role=h["t"].roles.get(code="cashier"))
    open_till(till)
    cashier = api(till)
    assert cashier.get(f"/api/v1/folios/{folio.id}/").status_code == 200
    assert cashier.post(f"/api/v1/stays/{res.id}/check-out/", {}, format="json").status_code == 403
    assert cashier.post(f"/api/v1/folios/{folio.id}/charges/", {"kind": "service", "description": "x", "amount": "5"}, format="json").status_code == 403
    pay = cashier.post(f"/api/v1/folios/{folio.id}/payments/", {"amount": "220.00", "method": "cash", "idempotency_key": "p1"}, format="json")
    assert pay.status_code == 201 and Decimal(pay.data["balance"]) == 0
    assert cashier.post(f"/api/v1/folios/{folio.id}/payments/", {"amount": "220.00", "method": "cash", "idempotency_key": "p1"}, format="json").status_code == 200
    line = folio.lines.get(kind="payment")
    assert cashier.post(f"/api/v1/folios/{folio.id}/reverse/", {"line": str(line.id), "reason": "x"}, format="json").status_code == 403
    # receptionist may check out but cannot waive a balance
    rec = api(User.objects.create_user("r@a.test", "Pw-Strong-123!", tenant=h["t"], role=h["t"].roles.get(code="receptionist")))
    assert admin.post(f"/api/v1/folios/{folio.id}/charges/", {"kind": "minibar", "description": "Cola", "amount": "3.50"}, format="json").status_code == 201
    assert rec.post(f"/api/v1/stays/{res.id}/check-out/", {"allow_unpaid": True}, format="json").status_code == 403
    assert rec.post(f"/api/v1/stays/{res.id}/check-out/", {}, format="json").status_code == 400   # 3.50 owing
    assert admin.post(f"/api/v1/stays/{res.id}/check-out/", {"allow_unpaid": True}, format="json").status_code == 200
    assert AuditLog.objects.filter(action="reservation.checked_out", resource_id=str(res.id)).exists()
    # another hotel sees nothing and cannot act
    tb, ab = make_hotel("Hotel B", "hotel-b", "b@b.test")
    other = api(ab)
    assert other.get("/api/v1/folios/").data["count"] == 0
    assert other.get(f"/api/v1/folios/{folio.id}/").status_code == 404
    assert other.post(f"/api/v1/stays/{res.id}/check-out/", {}, format="json").status_code == 404
    assert other.post(f"/api/v1/folios/{folio.id}/payments/", {"amount": "1", "method": "cash"}, format="json").status_code == 404


def test_today_dashboard_and_branch_scope(h):
    east = Branch.objects.create(tenant=h["t"], name="East", code="EAST")
    cat = h["rooms"][0].category
    er = Room.objects.create(tenant=h["t"], branch=east, category=cat, number="E1")
    rs.create_reservation(tenant=h["t"], branch=east, guest=h["guest"], items=[{"room": er}], check_in=D(0), check_out=D(1), adults=1, source="walk_in")
    booking(h, h["rooms"][0], 0, 1)
    assert len(api(h["admin"]).get("/api/v1/frontdesk/today/").data["arrivals"]) == 2
    mgr = User.objects.create_user("m@a.test", "Pw-Strong-123!", tenant=h["t"], branch=h["main"], role=h["t"].roles.get(code="branch_manager"))
    assert len(api(mgr).get("/api/v1/frontdesk/today/").data["arrivals"]) == 1
