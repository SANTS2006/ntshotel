from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.inventory import services as inv
from apps.inventory.models import InventoryItem, Supplier
from apps.reservations import services as rs
from apps.reservations.models import Guest
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db
TODAY = lambda: timezone.now().date()  # noqa: E731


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
    t.timezone = "UTC"
    t.settings = {**t.settings, "timezone": "UTC", "tax_rate_percent": 10}
    t.save()
    main = Branch.objects.get(tenant=t, is_main=True)

    def staff(email, role):
        return User.objects.create_user(email, "Pw-Strong-123!", tenant=t, branch=main, role=t.roles.get(code=role))

    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price="100.00")
    room = Room.objects.create(tenant=t, branch=main, category=cat, number="101", max_adults=2)
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Jane")
    return dict(t=t, admin=admin, main=main, room=room, guest=guest, staff=staff)


def stay(h):
    res = rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["room"]}],
                                check_in=date.today(), check_out=date.today() + timedelta(days=2), adults=1,
                                source="walk_in")
    return fd.check_in(res, user=h["admin"])


def stock(h):
    """10 units bought at 3.00, then 10 more at 5.00 (average 4.00), 5 used."""
    item = InventoryItem.objects.create(tenant=h["t"], branch=h["main"], name="Soap", category="toiletries")
    supplier = Supplier.objects.create(tenant=h["t"], name="S")
    approver = h["staff"]("boss@a.test", "general_manager")
    for cost in ("3", "5"):
        order = inv.request_purchase(supplier=supplier, branch=h["main"], lines=[(item, Decimal("10"), Decimal(cost))],
                                     user=h["admin"])
        order = inv.decide_purchase(order, True, user=approver)
        inv.receive_goods(order, {order.lines.get().pk: Decimal("10")}, user=h["admin"])
    return inv.move_stock(item, "issued", Decimal("5"), user=h["admin"])


def test_profit_and_loss_adds_income_and_costs_from_records(h):
    stay(h)                                     # rooms 200, tax 20
    assert stock(h).average_cost == Decimal("4.0000")
    admin = api(h["admin"])
    made = admin.post("/api/v1/expenses/", {"category": "utilities", "description": "Power", "amount": "30",
                                            "incurred_on": TODAY()}, format="json")
    assert made.status_code == 201, made.data
    wrong = admin.post("/api/v1/expenses/", {"category": "rent", "description": "Typo", "amount": "999",
                                             "incurred_on": TODAY()}, format="json").data
    assert admin.post(f"/api/v1/expenses/{wrong['id']}/void/", {"reason": "typo"}).status_code == 200
    assert admin.post(f"/api/v1/expenses/{wrong['id']}/void/", {"reason": "again"}).status_code == 400
    assert admin.delete(f"/api/v1/expenses/{wrong['id']}/").status_code == 405

    data = admin.get("/api/v1/reports/profit-and-loss/").data
    s = data["summary"]
    assert (s["total_income"], s["total_costs"], s["net_profit"]) == ("200.00", "50.00", "150.00")
    assert s["tax_collected_not_income"] == "20.00"
    assert ["Costs", "Stock used, damaged or expired", "20.00"] in data["rows"]
    assert admin.get("/api/v1/reports/profit-and-loss/", {"export": "xlsx"}).status_code == 200
    assert api(h["staff"]("desk@a.test", "receptionist")).get("/api/v1/reports/profit-and-loss/").status_code == 403


def test_expenses_are_private_to_the_hotel(h):
    body = {"category": "rent", "description": "x", "amount": "10", "incurred_on": TODAY()}
    made = api(h["admin"]).post("/api/v1/expenses/", body, format="json").data
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).get(f"/api/v1/expenses/{made['id']}/").status_code == 404
    foreign = api(other).post("/api/v1/expenses/", {**body, "branch": str(h["main"].pk)}, format="json")
    assert foreign.status_code == 400
    assert api(h["staff"]("desk@a.test", "receptionist")).get("/api/v1/expenses/").status_code == 403


def test_dashboard_shows_real_figures_by_role(h):
    stay(h)
    cards = lambda r: {c["key"]: c["value"] for c in r.data["cards"]}  # noqa: E731
    admin = api(h["admin"]).get("/api/v1/dashboard/")
    assert admin.status_code == 200 and cards(admin)["in_house"] == "1" and cards(admin)["occupancy"] == "100.0%"
    assert cards(admin)["outstanding"] == "220.00" and admin.data["room_status"] == {"occupied": 1}
    cleaner = api(h["staff"]("hk@a.test", "housekeeping_staff")).get("/api/v1/dashboard/")
    assert "outstanding" not in cards(cleaner) and "in_house" not in cards(cleaner) and "housekeeping" in cards(cleaner)
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert cards(api(other).get("/api/v1/dashboard/"))["in_house"] == "0"
    boss = User.objects.create_superuser("root@x.test", "Pw-Strong-123!")
    assert cards(api(boss).get("/api/v1/dashboard/"))["hotels"] == "2"
    assert api().get("/api/v1/dashboard/").status_code == 401


def test_cash_drawer_expense_and_refund_kind(h):
    shift = open_till(h["admin"], h["main"], "100")
    url = f"/api/v1/shifts/{shift.pk}/movements/"
    assert api(h["admin"]).post(url, {"kind": "refund", "amount": "5", "reason": "x"}).status_code == 400
    assert api(h["admin"]).post(url, {"kind": "expense", "amount": "5", "reason": "x"}).status_code in (200, 201)
    assert api(h["admin"]).get("/api/v1/reports/profit-and-loss/").data["summary"]["total_costs"] == "5.00"


def month_start(months_ago):
    day = TODAY().replace(day=1)
    for _ in range(months_ago):
        day = (day - timedelta(days=1)).replace(day=1)
    return day


def pnl(client, start, end):
    return client.get("/api/v1/reports/profit-and-loss/", {"start": start, "end": end}).data


def test_assets_depreciate_monthly_and_disposal_books_the_loss(h):
    admin = api(h["admin"])
    bought = month_start(3)
    made = admin.post("/api/v1/fixed-assets/", {"name": "Generator", "category": "equipment", "cost": "1000",
                                                "salvage_value": "100", "acquired_on": bought,
                                                "useful_life_months": 7}, format="json")
    assert made.status_code == 201, made.data
    bad = admin.post("/api/v1/fixed-assets/", {"name": "x", "category": "other", "cost": "10", "salvage_value": "10",
                                               "acquired_on": bought, "useful_life_months": 5}, format="json")
    assert bad.status_code == 400
    last_month_end = month_start(0) - timedelta(days=1)
    data = pnl(admin, bought, last_month_end)  # three whole months of 900 / 7
    assert ["Costs", "Depreciation", "385.71"] in data["rows"]
    assert Decimal(admin.get("/api/v1/fixed-assets/").data["results"][0]["book_value"]) == Decimal("614.29")

    sold = admin.post(f"/api/v1/fixed-assets/{made.data['id']}/dispose/",
                      {"disposed_on": TODAY(), "proceeds": "500", "reason": "sold"}, format="json")
    assert sold.status_code == 200, sold.data
    assert admin.post(f"/api/v1/fixed-assets/{made.data['id']}/dispose/",
                      {"disposed_on": TODAY(), "proceeds": "1", "reason": "again"}, format="json").status_code == 400
    book = Decimal(sold.data["book_value"])
    rows = pnl(admin, month_start(0), TODAY())["rows"]
    assert ["Costs", "Loss (gain) on disposal of assets", str(book - 500)] in rows
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).get(f"/api/v1/fixed-assets/{made.data['id']}/").status_code == 404
    assert api(h["staff"]("r@a.test", "receptionist")).get("/api/v1/fixed-assets/").status_code == 403


def test_income_tax_is_an_estimate_only_when_a_rate_is_set(h):
    admin = api(h["admin"])
    stay(h)
    assert "estimated_income_tax" not in pnl(admin, TODAY(), TODAY())["summary"]
    assert admin.patch("/api/v1/hotel/settings/", {"income_tax_rate_percent": "30"}, format="json").status_code == 200
    summary = pnl(admin, TODAY(), TODAY())["summary"]
    assert (summary["estimated_income_tax"], summary["profit_after_estimated_tax"]) == ("60.00", "140.00")


def test_hotel_settings_are_limited_to_hotel_admins_and_listed_fields(h):
    admin = api(h["admin"])
    changed = admin.patch("/api/v1/hotel/settings/", {"name": "New name", "primary_color": "#112233",
                          "restaurant_enabled": True, "monime_financial_account_id": "acc-x", "status": "suspended",
                          "slug": "stolen"}, format="json")
    assert changed.status_code == 200, changed.data
    h["t"].refresh_from_db()
    assert (h["t"].name, h["t"].primary_color, h["t"].slug, h["t"].status) == ("New name", "#112233", "hotel-a", "active")
    assert h["t"].settings["restaurant_enabled"] is True and "monime_financial_account_id" not in h["t"].settings
    assert admin.patch("/api/v1/hotel/settings/", {"primary_color": "red"}, format="json").status_code == 400
    assert admin.patch("/api/v1/hotel/settings/", {"check_out_time": "25:00"}, format="json").status_code == 400
    for role in ("receptionist", "branch_manager"):
        assert api(h["staff"](f"{role}@a.test", role)).patch("/api/v1/hotel/settings/", {"name": "x"},
                                                             format="json").status_code == 403
