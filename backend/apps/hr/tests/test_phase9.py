from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import InvitationToken, User
from apps.accounts.tests.test_core import make_hotel
from apps.guestcare.models import Notification
from apps.hr.models import Employee
from apps.inventory.models import InventoryItem, StockMovement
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

    def staff(email, role, branch=None):
        return User.objects.create_user(email, PW, tenant=t, branch=branch, role=t.roles.get(code=role),
                                        full_name=email.split("@")[0])
    return dict(t=t, admin=admin, main=main, staff=staff)


def employee(h, user, number):
    return Employee.objects.create(tenant=h["t"], user=user, employee_number=number, hire_date=date(2020, 1, 1))


def new_staff(client, role, email="new@a.test", **extra):
    return client.post("/api/v1/staff/", {"email": email, "full_name": "New Person", "role": role, **extra}, format="json")


def test_staff_api_blocks_privilege_escalation(h):
    hr = h["staff"]("hr@a.test", "hr_manager")
    c = api(hr)
    for forbidden in ("tenant_admin", "general_manager", "accountant"):
        assert new_staff(c, forbidden).status_code == 400, forbidden
    made = new_staff(c, "receptionist")
    assert made.status_code == 201, made.data
    assert "password" not in str(made.data).replace("must_change_password", "") and "token" not in str(made.data)
    assert new_staff(c, "receptionist").status_code == 400                                 # duplicate email
    assert c.patch(f"/api/v1/staff/{made.data['id']}/", {"role": "tenant_admin"}).status_code == 400
    assert c.patch(f"/api/v1/staff/{h['admin'].id}/", {"full_name": "x"}).status_code == 400
    assert c.post(f"/api/v1/staff/{h['admin'].id}/deactivate/").status_code == 400
    assert c.patch(f"/api/v1/staff/{hr.id}/", {"role": "receptionist"}).status_code == 400   # self
    assert new_staff(api(h["staff"]("r@a.test", "receptionist")), "cashier", "z@a.test").status_code == 403
    assert new_staff(api(h["admin"]), "accountant", "acc@a.test").status_code == 201


def test_staff_deactivation_kills_invite_and_scoping_holds(h):
    made = new_staff(api(h["admin"]), "receptionist")
    user = User.objects.get(pk=made.data["id"])
    base = f"/api/v1/staff/{user.id}/"
    assert api(h["admin"]).post(base + "deactivate/").status_code == 200
    assert not InvitationToken.objects.filter(user=user, used_at__isnull=True).exists()
    assert api(h["admin"]).post(base + "reactivate/").status_code == 400                    # never onboarded
    assert api(h["admin"]).post(base + "resend-invitation/").status_code == 200
    assert InvitationToken.objects.filter(user=user, used_at__isnull=True).count() == 1

    other_branch = Branch.objects.create(tenant=h["t"], name="Two", code="TWO")
    manager = h["staff"]("bm@a.test", "branch_manager", h["main"])
    assert new_staff(api(manager), "receptionist", "q@a.test", branch=str(other_branch.id)).status_code == 400
    ok = new_staff(api(manager), "receptionist", "q@a.test")
    assert ok.status_code == 201 and str(ok.data["branch"]) == str(h["main"].id)
    assert api(manager).get(base).status_code == 404                                        # hotel-level account

    _, b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(b).get(base).status_code == 404
    assert api(b).post(base + "deactivate/").status_code == 404


def test_attendance_and_leave(h):
    desk = h["staff"]("r@a.test", "receptionist")
    hr = h["staff"]("hr@a.test", "hr_manager")
    c = api(desk)
    assert c.post("/api/v1/my/clock-in/").status_code == 400                                # no employee record
    employee(h, desk, "E1")
    employee(h, hr, "E2")
    assert c.post("/api/v1/my/clock-in/").status_code == 200
    assert c.post("/api/v1/my/clock-in/").status_code == 400
    assert c.post("/api/v1/my/clock-out/").status_code == 200
    body = {"kind": "annual", "start_date": D(5).isoformat(), "end_date": D(8).isoformat()}
    leave = c.post("/api/v1/my/leave/", body)
    assert leave.status_code == 201, leave.data
    assert c.post("/api/v1/my/leave/", body).status_code == 400                             # overlap
    assert c.get("/api/v1/leave-requests/").status_code == 403
    assert api(hr).post(f"/api/v1/leave-requests/{leave.data['id']}/decide/", {"approve": True}).status_code == 200
    own = api(hr).post("/api/v1/my/leave/", body)
    assert api(hr).post(f"/api/v1/leave-requests/{own.data['id']}/decide/", {"approve": True}).status_code == 400
    assert c.post(f"/api/v1/my/leave/{own.data['id']}/cancel/").status_code == 404


def test_payroll_calculation_approval_separation_and_privacy(h):
    hr = h["staff"]("hr@a.test", "hr_manager")
    boss = h["admin"]
    desk = h["staff"]("r@a.test", "receptionist")
    peer = h["staff"]("p@a.test", "receptionist")
    e_desk, e_hr = employee(h, desk, "E1"), employee(h, hr, "E2")
    salary = {"employee": str(e_desk.id), "effective_from": "2020-01-01", "basic": "1000.00", "components": [
        {"name": "Housing", "kind": "earning", "calc": "percent", "value": "10"},
        {"name": "Tax", "kind": "deduction", "calc": "fixed", "value": "150"}]}
    assert api(desk).post("/api/v1/salaries/", salary, format="json").status_code == 403
    assert api(hr).post("/api/v1/salaries/", {**salary, "employee": str(e_hr.id)}, format="json").status_code == 400
    assert api(hr).post("/api/v1/salaries/", salary, format="json").status_code == 201

    period = api(hr).post("/api/v1/payroll-periods/", {"year": 2026, "month": 11})
    assert period.status_code == 201, period.data
    assert api(hr).post("/api/v1/payroll-periods/", {"year": 2026, "month": 11}).status_code == 400
    url = f"/api/v1/payroll-periods/{period.data['id']}/"
    adj = {"employee": str(e_desk.id), "name": "Bonus", "kind": "earning", "amount": "50"}
    r = api(hr).post(url + "adjustments/", adj)
    assert r.status_code == 200 and r.data["payslips"][0]["net"] == "1000.00", r.data       # 1000+100+50-150
    assert api(hr).post(url + "adjustments/", {**adj, "employee": str(e_hr.id)}).status_code == 400
    assert api(desk).get("/api/v1/my/salary/").data["payslips"] == []                       # not visible before approval
    assert api(boss).post(url + "regenerate/").status_code == 200
    assert api(hr).post(url + "submit/").status_code == 200
    assert api(boss).post(url + "decide/", {"approve": True}).status_code == 400            # boss recalculated it
    assert api(hr).post(url + "decide/", {"approve": True}).status_code == 400              # hr added the bonus
    gm = h["staff"]("gm@a.test", "general_manager")
    assert api(gm).post(url + "decide/", {"approve": True}).status_code == 200
    assert api(hr).post(url + "adjustments/", adj).status_code == 400                       # locked

    slip = api(desk).get("/api/v1/my/salary/").data["payslips"][0]
    assert Notification.objects.filter(user=desk, kind="payslip").count() == 1
    pdf = api(desk).get(f"/api/v1/my/payslips/{slip['id']}/pdf/")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert api(peer).get(f"/api/v1/my/payslips/{slip['id']}/pdf/").status_code == 404
    assert api(peer).get("/api/v1/payslips/").status_code == 403
    pay = f"/api/v1/payslips/{slip['id']}/pay/"
    assert api(hr).post(pay, {"method": "bank_transfer"}).status_code == 400                # reference required
    assert api(hr).post(pay, {"method": "bank_transfer", "reference": "TX1"}).status_code == 200
    assert api(hr).post(pay, {"method": "cash"}).status_code == 400
    assert api(hr).get(url).data["status"] == "paid"

    _, b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(b).get(url).status_code == 404
    assert api(b).get(f"/api/v1/payslips/{slip['id']}/").status_code == 404
    assert api(b).post("/api/v1/salaries/", salary, format="json").status_code == 404


def test_stock_and_purchasing_workflow(h):
    keeper = h["staff"]("s@a.test", "storekeeper", h["main"])
    hk = h["staff"]("hkm@a.test", "housekeeping_manager", h["main"])
    accountant = h["staff"]("acc@a.test", "accountant")
    k = api(keeper)
    sup = k.post("/api/v1/suppliers/", {"name": "Acme"})
    item = k.post("/api/v1/inventory-items/", {"name": "Soap", "category": "toiletries", "min_level": "5", "quantity": "99"})
    assert sup.status_code == 201 and item.status_code == 201, (sup.data, item.data)
    assert item.data["quantity"] == "0.00"                                                  # only movements change stock
    items = f"/api/v1/inventory-items/{item.data['id']}/"
    assert api(hk).post(items + "movements/", {"kind": "received", "quantity": "1"}).status_code == 403

    order = api(hk).post("/api/v1/purchases/", {"supplier": sup.data["id"], "lines": [
        {"item": item.data["id"], "quantity": "20", "unit_cost": "2.00"}]}, format="json")
    assert order.status_code == 201, order.data
    url = f"/api/v1/purchases/{order.data['id']}/"
    line = order.data["lines"][0]["id"]
    receive = lambda q: k.post(url + "receive/", {"lines": [{"line": line, "quantity": q}]}, format="json")  # noqa: E731
    assert receive("1").status_code == 400                                                  # not approved yet
    assert api(hk).post(url + "decide/", {"approve": True}).status_code == 403
    assert k.post(url + "decide/", {"approve": True}).status_code == 200
    assert receive("12").data["status"] == "partial"
    assert receive("9").status_code == 400
    pay = lambda a: api(accountant).post(url + "pay/", {"amount": a, "method": "cash"})  # noqa: E731
    assert pay("25").status_code == 400                                                     # only 24 received
    assert pay("24").status_code == 200
    assert receive("8").data["status"] == "received"
    assert k.get(f"/api/v1/suppliers/{sup.data['id']}/").data["balance"] == "16.00"
    assert api(hk).get(f"/api/v1/suppliers/{sup.data['id']}/").data["balance"] is None

    assert k.post(items + "movements/", {"kind": "issued", "quantity": "16"}).status_code == 200
    assert Notification.objects.filter(user=keeper, kind="low_stock").count() == 1
    assert k.post(items + "movements/", {"kind": "issued", "quantity": "50"}).status_code == 400
    assert k.post(items + "movements/", {"kind": "damaged", "quantity": "1"}).status_code == 400   # needs a reason
    obj = InventoryItem.objects.get(pk=item.data["id"])
    assert obj.quantity == Decimal("4.00")
    assert sum(m.change for m in StockMovement.objects.filter(item=obj)) == obj.quantity
    with pytest.raises(PermissionError):
        StockMovement.objects.first().delete()

    own = k.post("/api/v1/purchases/", {"supplier": sup.data["id"], "lines": [
        {"item": item.data["id"], "quantity": "1", "unit_cost": "1"}]}, format="json")
    assert k.post(f"/api/v1/purchases/{own.data['id']}/decide/", {"approve": True}).status_code == 400
    assert api(hk).get(f"/api/v1/purchases/{own.data['id']}/").status_code == 404           # requesters see their own

    _, b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(b).get(items).status_code == 404
    assert api(b).get(url).status_code == 404
    foreign = api(b).post("/api/v1/purchases/", {"supplier": sup.data["id"], "lines": [
        {"item": item.data["id"], "quantity": "1", "unit_cost": "1"}]}, format="json")
    assert foreign.status_code == 400


def test_missing_booleans_in_form_data_are_not_read_as_false(h):
    admin = api(h["admin"])
    made = admin.post("/api/v1/menu/", {"category": "Mains", "name": "Rice", "price": "8"}, format="multipart")
    assert made.status_code == 201 and made.data["is_available"] is True, made.data
    assert admin.post("/api/v1/room-categories/", {"name": "Std", "base_price": "10"}).data["is_active"] is True
    desk = h["staff"]("r@a.test", "receptionist")
    employee(h, desk, "E1")
    leave = api(desk).post("/api/v1/my/leave/", {"kind": "sick", "start_date": D(1).isoformat(), "end_date": D(1).isoformat()})
    assert admin.post(f"/api/v1/leave-requests/{leave.data['id']}/decide/", {}).status_code == 400   # not a silent "reject"
