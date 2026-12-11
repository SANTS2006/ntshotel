import pytest

from apps.rooms.models import RoomCategory
from apps.tenants.models import Branch, RecordHistory

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def test_platform_edits_removes_and_restores_records_with_history(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    cat = RoomCategory.objects.create(tenant=palm, name="Deluxe", base_price=100)
    c = as_user(admin)
    listed = c.get(f"/api/v1/platform/records/?module=room-categories&tenant={palm.pk}").data
    assert listed["count"] == 1 and listed["results"][0]["hotel"] == "Palm"
    assert as_user(owner).get("/api/v1/platform/records/?module=room-categories").status_code == 403  # hotels never reach this
    url = f"/api/v1/platform/records/room-categories/{cat.pk}/"
    assert c.patch(url, {"name": "Suite"}, format="json").status_code == 400  # a reason is required
    r = c.patch(url, {"name": "Suite", "base_price": "bad", "reason": "Typo"}, format="json")
    assert r.status_code == 400
    assert c.patch(url, {"name": "Suite", "is_active": False, "reason": "Typo"}, format="json").status_code == 200
    cat.refresh_from_db()
    assert cat.name == "Suite" and cat.is_active  # only the listed fields can change
    assert c.post(url + "remove/", {"reason": "Duplicate"}, format="json").status_code == 200
    cat.refresh_from_db()
    assert not cat.is_active and RoomCategory.objects.filter(pk=cat.pk).exists()  # kept, only switched off
    assert c.get("/api/v1/platform/records/removals/").data[0]["restorable"] is True
    assert c.post(url + "restore/", {"reason": "Mistake"}, format="json").status_code == 200
    detail = c.get(url).data
    assert [h["action"] for h in detail["history"]] == ["restore", "delete", "edit"]
    assert detail["history"][2]["previous"]["name"] == "Deluxe"
    with pytest.raises(PermissionError):
        RecordHistory.objects.first().delete()


def test_staff_removal_ends_sessions_and_main_branch_is_protected(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    assert c.post(f"/api/v1/platform/records/staff/{owner.pk}/remove/", {"reason": "Left"}, format="json").status_code == 200
    owner.refresh_from_db()
    assert owner.is_active is False
    main = Branch.objects.filter(tenant=palm, is_main=True).first() or Branch.objects.create(tenant=palm, name="M", code="M", is_main=True)
    assert c.post(f"/api/v1/platform/records/branches/{main.pk}/remove/", {"reason": "x"}, format="json").status_code == 400
    assert c.get("/api/v1/platform/records/?module=payments").status_code == 404  # money records are not in here
