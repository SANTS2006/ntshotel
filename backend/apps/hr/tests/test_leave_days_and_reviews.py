from datetime import date, timedelta

import pytest

from apps.accounts.tests.test_core import make_hotel
from apps.hr import rota
from apps.hr.models import LeaveRequest

from .test_phase9 import D, _c, api, h  # noqa: F401  (fixtures)
from .test_rota_and_reports import report, team  # noqa: F401

pytestmark = pytest.mark.django_db

YEAR = date.today().year + 1
MONDAY = date(YEAR, 3, 1) + timedelta(days=(-date(YEAR, 3, 1).weekday()) % 7)


def ask(user, first, last, kind="annual"):
    return api(user).post("/api/v1/my/leave/", {"kind": kind, "start_date": str(first), "end_date": str(last)})


def test_leave_counts_working_days_only(h, team):
    m, rita, record = team["manager"], team["rita"], team["record"]
    assert api(m).post("/api/v1/holidays/", {"date": str(MONDAY + timedelta(2)), "name": "Holiday"}).status_code == 201
    assert api(m).post("/api/v1/holidays/", {"date": str(MONDAY + timedelta(2)), "name": "Twice"}).status_code == 400
    h["t"].settings = {**h["t"].settings, "annual_leave_days": 4}
    h["t"].save()
    leave = ask(rita, MONDAY, MONDAY + timedelta(6))  # a week: 5 weekdays less 1 holiday
    assert leave.status_code == 201, leave.data
    assert api(m).post(f"/api/v1/leave-requests/{leave.data['id']}/decide/", {"approve": True}).status_code == 200
    record.refresh_from_db()
    assert rota.leave_days(record, "annual", YEAR, ["approved"]) == 4
    h["t"].settings = {**h["t"].settings, "leave_rest_days": "none"}  # approved leave is not recounted
    h["t"].save()
    record.refresh_from_db()
    assert rota.leave_days(record, "annual", YEAR, ["approved"]) == 4
    assert len(LeaveRequest.objects.get(pk=leave.data["id"]).counted) == 4


def test_each_person_can_have_different_rest_days(h, team):
    m, record = team["manager"], team["record"]
    url = f"/api/v1/employees/{record.pk}/"
    assert api(m).patch(url, {"rest_days": "funday"}).status_code == 400
    assert api(m).patch(url, {"rest_days": "Tuesday, wed"}).data["rest_days"] == "tue,wed"
    record.refresh_from_db()
    assert len(rota.working_dates(record, MONDAY, MONDAY + timedelta(6))) == 5
    record.rest_days = "none"
    assert len(rota.working_dates(record, MONDAY, MONDAY + timedelta(6))) == 7


def test_branch_managers_cannot_change_hotel_holidays(h, team):
    local = h["staff"]("local@a.test", "hr_manager", h["main"])
    assert api(local).post("/api/v1/holidays/", {"date": str(MONDAY), "name": "x"}).status_code == 403


def review(user, record, **extra):
    body = {"employee": str(record.pk), "period_start": str(D(-30)), "period_end": str(D(0)), "quality": 4,
            "punctuality": 5, "teamwork": 4, "guest_service": 5, "comments": "Good", **extra}
    return api(user).post("/api/v1/performance-reviews/", body)


def test_reviews_are_shared_acknowledged_and_then_kept(h, team):
    m, rita, record = team["manager"], team["rita"], team["record"]
    assert review(m, record, quality=6).status_code == 400
    made = review(m, record)
    assert made.status_code == 201, made.data
    assert made.data["overall"] == 4.5
    assert review(m, record).status_code == 400  # overlapping period
    assert api(rita).get("/api/v1/performance-reviews/").status_code == 403
    assert api(rita).get("/api/v1/my/performance-reviews/").data[0]["comments"] == "Good"
    assert report(h["admin"], "staff-performance")["rows"][0][-1] == 4.5
    url = f"/api/v1/my/performance-reviews/{made.data['id']}/acknowledge/"
    assert api(rita).post(url, {"comment": "Thanks"}).status_code == 200
    assert api(rita).post(url, {}).status_code == 400
    assert api(m).delete(f"/api/v1/performance-reviews/{made.data['id']}/").status_code == 400


def test_reviews_stay_inside_the_hotel_and_are_not_self_written(h, team):
    from .test_phase9 import employee
    m, record = team["manager"], team["record"]
    made = review(m, record).data["id"]
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert review(other, record).status_code == 404
    assert api(other).delete(f"/api/v1/performance-reviews/{made}/").status_code == 404
    assert api(m).post(f"/api/v1/my/performance-reviews/{made}/acknowledge/", {}).status_code == 404
    mine = employee(h, m, "E9")
    assert review(m, mine).status_code == 400
