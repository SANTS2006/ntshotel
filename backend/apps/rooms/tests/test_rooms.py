import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.audit_logs.models import AuditLog
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db


def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def hotels():
    ta, aa = make_hotel("Hotel A", "hotel-a", "a@a.test")
    tb, ab = make_hotel("Hotel B", "hotel-b", "b@b.test")
    return ta, aa, tb, ab


def make_category(admin, name="Standard", shared=False):
    r = client(admin).post("/api/v1/room-categories/", {"name": name, "base_price": "50.00", "is_shared": shared}, format="json")
    assert r.status_code == 201, r.data
    return r.data["id"]


def make_room(admin, cat, number="101", branch=None, **extra):
    branch = branch or Branch.objects.get(tenant=admin.tenant, is_main=True)
    r = client(admin).post("/api/v1/rooms/", {"category": cat, "number": number, "branch": str(branch.id), **extra}, format="json")
    return r


def test_create_room_and_effective_price(hotels):
    ta, aa, *_ = hotels
    cat = make_category(aa)
    r = make_room(aa, cat, "101")
    assert r.status_code == 201, r.data
    assert r.data["effective_price"] == "50.00"
    r2 = make_room(aa, cat, "102", price_per_night="75.00")
    assert r2.data["effective_price"] == "75.00"
    assert make_room(aa, cat, "101").status_code == 400  # duplicate number in branch


def test_cross_tenant_relations_rejected(hotels):
    ta, aa, tb, ab = hotels
    foreign_cat = make_category(ab, "Deluxe")
    foreign_branch = Branch.objects.get(tenant=tb, is_main=True)
    assert make_room(aa, foreign_cat, "201").status_code == 400                         # foreign category
    own_cat = make_category(aa)
    assert make_room(aa, own_cat, "202", branch=foreign_branch).status_code == 400      # foreign branch


def test_room_idor_across_tenants(hotels):
    ta, aa, tb, ab = hotels
    room_b = Room.objects.get(pk=make_room(ab, make_category(ab), "B1").data["id"])
    c = client(aa)
    assert c.get(f"/api/v1/rooms/{room_b.id}/").status_code == 404
    assert c.patch(f"/api/v1/rooms/{room_b.id}/", {"name": "x"}, format="json").status_code == 404
    assert c.post(f"/api/v1/rooms/{room_b.id}/set-status/", {"status": "dirty"}, format="json").status_code == 404
    assert c.delete(f"/api/v1/rooms/{room_b.id}/").status_code == 404
    assert c.get("/api/v1/rooms/").data["count"] == 0


def test_branch_manager_sees_only_own_branch(hotels):
    ta, aa, *_ = hotels
    main = Branch.objects.get(tenant=ta, is_main=True)
    east = Branch.objects.create(tenant=ta, name="East", code="EAST")
    cat = make_category(aa)
    make_room(aa, cat, "M1", branch=main)
    east_room = Room.objects.get(pk=make_room(aa, cat, "E1", branch=east).data["id"])
    mgr = User.objects.create_user("m@a.test", "Pw-Strong-123!", tenant=ta, branch=main, role=ta.roles.get(code="branch_manager"))
    c = client(mgr)
    assert [r["number"] for r in c.get("/api/v1/rooms/").data["results"]] == ["M1"]
    assert c.get(f"/api/v1/rooms/{east_room.id}/").status_code == 404
    # branch-bound user cannot target another branch...
    assert make_room(mgr, cat, "M2", branch=east).status_code == 400
    # ...and when none is sent, the room lands in their own branch
    r = client(mgr).post("/api/v1/rooms/", {"category": cat, "number": "M3"}, format="json")
    assert r.status_code == 201, r.data
    assert Room.objects.get(pk=r.data["id"]).branch_id == main.id


def test_status_permissions_and_audit(hotels):
    ta, aa, *_ = hotels
    room = make_room(aa, make_category(aa), "101").data["id"]
    rec = User.objects.create_user("r@a.test", "Pw-Strong-123!", tenant=ta, role=ta.roles.get(code="receptionist"))
    hk = User.objects.create_user("h@a.test", "Pw-Strong-123!", tenant=ta, role=ta.roles.get(code="housekeeping_manager"))
    assert client(rec).get("/api/v1/rooms/").status_code == 200
    assert client(rec).patch(f"/api/v1/rooms/{room}/", {"name": "x"}, format="json").status_code == 403
    assert client(rec).post(f"/api/v1/rooms/{room}/set-status/", {"status": "dirty"}, format="json").status_code == 403
    assert client(hk).post(f"/api/v1/rooms/{room}/set-status/", {"status": "dirty"}, format="json").status_code == 200
    assert Room.objects.get(pk=room).status == "dirty"
    assert AuditLog.objects.filter(action="room.status_changed", resource_id=room).exists()
    # status cannot be set through plain update
    client(aa).patch(f"/api/v1/rooms/{room}/", {"status": "occupied"}, format="json")
    assert Room.objects.get(pk=room).status == "dirty"


def test_delete_deactivates(hotels):
    ta, aa, *_ = hotels
    room = make_room(aa, make_category(aa), "101").data["id"]
    assert client(aa).delete(f"/api/v1/rooms/{room}/").status_code == 204
    assert Room.objects.get(pk=room).is_active is False


def test_beds_only_in_shared_rooms_and_unique_labels(hotels):
    ta, aa, *_ = hotels
    private = make_room(aa, make_category(aa, "Private"), "P1").data["id"]
    dorm = make_room(aa, make_category(aa, "Dorm", shared=True), "D1").data["id"]
    c = client(aa)
    assert c.post("/api/v1/beds/", {"room": private, "label": "A"}, format="json").status_code == 400
    r = c.post("/api/v1/beds/", {"room": dorm, "label": "A", "bed_type": "bunk_top"}, format="json")
    assert r.status_code == 201, r.data
    assert c.post("/api/v1/beds/", {"room": dorm, "label": "A"}, format="json").status_code == 400
    assert Room.objects.get(pk=dorm).beds.count() == 1


def test_room_block_validation_and_isolation(hotels):
    ta, aa, tb, ab = hotels
    room_b = make_room(ab, make_category(ab), "B1").data["id"]
    room_a = make_room(aa, make_category(aa), "A1").data["id"]
    c = client(aa)
    assert c.post("/api/v1/room-blocks/", {"room": room_b, "kind": "maintenance", "start_date": "2026-01-01", "end_date": "2026-01-02"}, format="json").status_code == 400
    assert c.post("/api/v1/room-blocks/", {"room": room_a, "kind": "maintenance", "start_date": "2026-01-05", "end_date": "2026-01-02"}, format="json").status_code == 400
    assert c.post("/api/v1/room-blocks/", {"room": room_a, "kind": "maintenance", "start_date": "2026-01-01", "end_date": "2026-01-02"}, format="json").status_code == 201


def test_category_name_unique_per_tenant_but_not_global(hotels):
    ta, aa, tb, ab = hotels
    make_category(aa, "Suite")
    make_category(ab, "Suite")  # allowed in another tenant
    assert client(aa).post("/api/v1/room-categories/", {"name": "suite", "base_price": "10"}, format="json").status_code == 400
    assert RoomCategory.objects.filter(name="Suite").count() == 2
