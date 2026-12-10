import pytest

from apps.tenants import billing
from apps.tenants.models import Plan

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def test_analytics_are_platform_only_and_come_from_real_records(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    plan = Plan.objects.create(name="Pro", code="pro", price=300, trial_days=0)
    billing.assign_plan(palm, plan)
    inv = billing.raise_invoice(tenant=palm, amount=300, description="x", subscription=palm.subscription)
    inv.status = "sent"
    inv.save()
    billing.mark_paid(inv, method="cash")
    assert as_user(owner).get("/api/v1/platform/analytics/").status_code == 403
    data = as_user(admin).get("/api/v1/platform/analytics/?range=7d").data
    assert data["kpis"]["hotels"] == 2 and data["kpis"]["active_subscriptions"] == 1
    from decimal import Decimal as D
    assert D(data["kpis"]["revenue_total"]) == 300 and D(data["kpis"]["mrr"]) == 300 and D(data["kpis"]["arr"]) == 3600
    assert data["by_plan"][0]["subscribers"] == 1 and sum(p["value"] for p in data["revenue_series"]) == 300
    assert as_user(admin).get("/api/v1/platform/analytics/?range=custom&from=bad&to=worse").status_code == 200
