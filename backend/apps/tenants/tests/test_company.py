import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.tenants.models import CompanyStatusHistory, Tenant

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def fresh(user):
    return User.objects.get(pk=user.pk)  # a real request loads the hotel again each time


def test_hotel_is_told_when_suspended_without_the_reason(two_hotels, monkeypatch):
    from apps.notifications import email
    sent = []
    monkeypatch.setattr(email.send_email_task, "delay", lambda *a, **k: sent.append(a))
    palm = two_hotels[0]
    as_user(two_hotels[4]).post(f"/api/v1/tenants/{palm.pk}/suspend/", {"reason": "Secret internal reason"}, format="json")
    assert sent and all("Secret internal reason" not in str(m) for m in sent) and any("suspended" in m[1].lower() for m in sent)


def test_suspend_needs_a_reason_and_cuts_the_hotel_off(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    assert c.post(f"/api/v1/tenants/{palm.pk}/suspend/", {}, format="json").status_code == 400
    assert c.post(f"/api/v1/tenants/{palm.pk}/suspend/", {"reason": "Unpaid agreement"}, format="json").status_code == 200
    assert as_user(fresh(owner)).get("/api/v1/rooms/").status_code == 403  # an access token already issued stops working
    assert as_user(fresh(reef_owner)).get("/api/v1/rooms/").status_code == 200
    public = APIClient().get("/api/v1/public/hotels/palm/").data
    assert public["unavailable"] == "suspended" and "Unpaid" not in str(public)  # the reason stays private
    assert c.post(f"/api/v1/tenants/{palm.pk}/activate/").status_code == 200
    assert as_user(fresh(owner)).get("/api/v1/rooms/").status_code == 200
    assert [h.to_status for h in CompanyStatusHistory.objects.filter(tenant=palm).order_by("created_at")] == ["suspended", "active"]


def test_delete_is_soft_listed_separately_and_restorable(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    assert as_user(owner).post(f"/api/v1/tenants/{palm.pk}/delete/", {"reason": "x"}, format="json").status_code == 403
    assert c.post(f"/api/v1/tenants/{palm.pk}/delete/", {"reason": "Closed down"}, format="json").status_code == 200
    palm.refresh_from_db()
    assert palm.status == "deleted" and palm.deleted_at
    assert APIClient().get("/api/v1/public/hotels/palm/").data["unavailable"] == "deleted"
    assert "Palm" not in str(APIClient().get("/api/v1/public/hotels/palm/").data)
    assert palm.slug not in [t["slug"] for t in c.get("/api/v1/tenants/").data["results"]]
    assert palm.slug in [t["slug"] for t in c.get("/api/v1/tenants/?deleted=1").data["results"]]
    assert c.post(f"/api/v1/tenants/{palm.pk}/suspend/", {"reason": "x"}, format="json").status_code == 400  # only restore
    assert c.post(f"/api/v1/tenants/{palm.pk}/restore/").status_code == 200
    assert as_user(fresh(owner)).get("/api/v1/rooms/").status_code == 200
    assert len(c.get(f"/api/v1/tenants/{palm.pk}/history/").data) == 2
