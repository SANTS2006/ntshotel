from datetime import date, timedelta
from decimal import Decimal

import pytest

from apps.accounts.tests.test_core import make_hotel
from apps.hr.models import LeaveRequest, RosterShift
from apps.inventory.models import InventoryItem, StockMovement
from apps.tenants.models import Department

from .test_phase9 import D, _c, api, employee, h  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db


@pytest.fixture
def team(h):
    manager = h["staff"]("hr@a.test", "hr_manager")
    rita = h["staff"]("rita@a.test", "receptionist", h["main"])
    return dict(manager=manager, rita=rita, record=employee(h, rita, "E1"))


def shift(user, record, day, start="08:00", end="16:00"):
    return api(user).post("/api/v1/rota/", {"employee": str(record.pk), "date": str(day), "start_time": start, "end_time": end})


def test_rota_rejects_overlaps_including_overnight_shifts(h, team):
    m, record = team["manager"], team["record"]
    first = shift(m, record, D(2), "22:00", "06:00")
    assert first.status_code == 201, first.data
    assert first.data["hours"] == 8.0
    assert shift(m, record, D(3), "05:00", "09:00").status_code == 400  # starts before the night shift ends
    assert shift(m, record, D(3), "06:00", "09:00").status_code == 201
    assert shift(m, record, D(4), "09:00", "09:00").status_code == 400
    mine = api(team["rita"]).get("/api/v1/my/rota/").data
    assert [x["date"] for x in mine] == [str(D(2)), str(D(3))]
    assert api(team["rita"]).get("/api/v1/rota/").status_code == 403


def test_rota_is_closed_to_other_hotels_and_keeps_the_past(h, team):
    m, record = team["manager"], team["record"]
    made = shift(m, record, D(1)).data["id"]
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert shift(other, record, D(2)).status_code == 404
    assert api(other).delete(f"/api/v1/rota/{made}/").status_code == 404
    old = RosterShift.objects.create(tenant=h["t"], employee=record, date=D(-3), start_time="08:00", end_time="16:00")
    assert api(m).delete(f"/api/v1/rota/{old.pk}/").status_code == 400
    assert api(m).delete(f"/api/v1/rota/{made}/").status_code == 204


def test_leave_cannot_be_planned_over_and_is_flagged_when_approved_later(h, team):
    m, record, rita = team["manager"], team["record"], team["rita"]
    assert shift(m, record, D(5)).status_code == 201
    leave = api(rita).post("/api/v1/my/leave/", {"kind": "annual", "start_date": str(D(5)), "end_date": str(D(6))}).data
    assert api(m).post(f"/api/v1/leave-requests/{leave['id']}/decide/", {"approve": True}).status_code == 200
    assert api(m).get("/api/v1/rota/").data["results"][0]["on_leave"] is True
    assert shift(m, record, D(6)).status_code == 400


def test_leave_balance_limits_requests_and_approvals(h, team):
    m, rita, record = team["manager"], team["rita"], team["record"]
    h["t"].settings = {**h["t"].settings, "annual_leave_days": 5, "leave_rest_days": "none"}
    h["t"].save()
    year = date.today().year + 1
    ask = lambda a, b, kind="annual": api(rita).post(  # noqa: E731
        "/api/v1/my/leave/", {"kind": kind, "start_date": str(a), "end_date": str(b)})
    first = ask(date(year, 3, 1), date(year, 3, 3))
    assert first.status_code == 201, first.data
    over = ask(date(year, 4, 1), date(year, 4, 3))  # pending days count too
    assert over.status_code == 400 and "2 day(s)" in str(over.data)
    assert ask(date(year, 5, 1), date(year, 5, 30), "unpaid").status_code == 201
    assert ask(date(year, 12, 31), date(year + 1, 1, 4)).status_code == 201  # split across two years

    h["t"].settings = {**h["t"].settings, "annual_leave_days": 2}
    h["t"].save()
    assert api(m).post(f"/api/v1/leave-requests/{first.data['id']}/decide/", {"approve": True}).status_code == 400
    assert LeaveRequest.objects.get(pk=first.data["id"]).status == "pending"

    rows = {x["kind"]: x for x in api(m).get(f"/api/v1/employees/{record.pk}/leave-balance/").data}
    assert rows["sick"]["entitlement"] is None and rows["sick"]["remaining"] is None
    assert rows["annual"]["entitlement"] == 2


def report(user, name):
    r = api(user).get(f"/api/v1/reports/{name}/", {"start": str(D(-7)), "end": str(D(0))})
    assert r.status_code == 200, r.data
    return r.data


def test_staff_and_department_reports_count_recorded_work(h, team):
    record = team["record"]
    department = Department.objects.get(tenant=h["t"], name="Front Office")
    record.department = department
    record.save()
    h["t"].settings = {**h["t"].settings, "leave_rest_days": "none"}
    h["t"].save()
    RosterShift.objects.create(tenant=h["t"], employee=record, date=D(-1), start_time="08:00", end_time="16:30")
    LeaveRequest.objects.create(tenant=h["t"], employee=record, kind="sick", status="approved", start_date=D(-10),
                                end_date=D(-6))
    row = report(h["admin"], "staff-performance")["rows"][0]
    assert row[:3] == ["E1", "rita", "Front Office"] and row[3] == 8.5 and row[5] == 2  # only days inside the period
    by_department = report(team["manager"], "department-activity")["rows"]
    assert by_department == [["Front Office", 1, 8.5, 0, 2, 0, 0]]
    assert api(team["rita"]).get("/api/v1/reports/staff-performance/").status_code == 403


def test_stock_movement_report_balances(h):
    item = InventoryItem.objects.create(tenant=h["t"], branch=h["main"], name="Soap", category="toiletries")
    move = lambda kind, change: StockMovement.objects.create(  # noqa: E731
        tenant=h["t"], branch=h["main"], item=item, kind=kind, change=Decimal(change), balance_after=0, unit_cost=Decimal("2"))
    move("received", "20")
    move("issued", "-5")
    move("damaged", "-1")
    move("adjustment", "-2")
    row = report(h["admin"], "stock-movements")["rows"][0]
    assert row[3:] == ["0.00", "20.00", "5.00", "1.00", "0.00", "-2.00", "12.00", "12.00"]
