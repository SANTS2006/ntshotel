import pytest

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def test_overview_and_withdrawal_export(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    data = as_user(admin).get(f"/api/v1/tenants/{palm.pk}/overview/").data
    assert data["hotel"]["slug"] == "palm" and data["administrators"][0]["email"] == "owner@palm.test" and data["subscription"] is None
    assert as_user(owner).get(f"/api/v1/tenants/{palm.pk}/overview/").status_code == 403
    r = as_user(admin).get("/api/v1/platform/withdrawals/export/")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv") and r.content.decode().startswith("number,")
