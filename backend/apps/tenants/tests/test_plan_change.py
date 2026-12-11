from datetime import timedelta

import pytest
from django.utils import timezone

from apps.tenants import billing
from apps.tenants.models import BillingInvoice, Plan

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def make(code, price, **kw):
    return Plan.objects.create(name=code.title(), code=code, price=price, trial_days=0, max_branches=kw.pop("max_branches", None), **kw)


def test_upgrade_is_prorated_invoiced_and_starts_only_when_paid(two_hotels):
    palm, owner, *_ = two_hotels
    small, big = make("small", 100), make("big", 200)
    sub = billing.assign_plan(palm, small)
    today = timezone.localdate()
    sub.period_start, sub.period_end = today - timedelta(days=15), today + timedelta(days=15)  # half way through
    sub.save()
    c = as_user(owner)
    quote = c.post("/api/v1/hotel/billing/plans/", {"plan": str(big.pk)}, format="json").data["quote"]
    assert quote["direction"] == "upgrade" and str(quote["amount"]) == "50.00"
    assert c.post("/api/v1/hotel/billing/plans/", {"plan": str(big.pk), "confirm": True}, format="json").status_code == 200
    sub.refresh_from_db()
    assert sub.plan_id == small.pk  # nothing changes until the money arrives
    inv = BillingInvoice.objects.get(upgrade_to=big)
    assert inv.amount == 50 and inv.status == "sent"
    billing.mark_paid(inv, method="cash")
    sub.refresh_from_db()
    assert sub.plan_id == big.pk and sub.price == 200


def test_other_currency_or_interval_switches_at_renewal_without_proration(two_hotels):
    palm, owner, *_ = two_hotels
    a = make("a", 100)
    b = Plan.objects.create(name="Yearly", code="yearly", price=900, currency="USD", interval="yearly", trial_days=0)
    sub = billing.assign_plan(palm, a)
    r = as_user(owner).post("/api/v1/hotel/billing/plans/", {"plan": str(b.pk), "confirm": True}, format="json")
    assert r.status_code == 200 and r.data["direction"] == "at_renewal" and r.data["invoice"] is None
    sub.period_end = timezone.localdate()
    sub.save()
    billing.run_cycle()
    sub.refresh_from_db()
    assert sub.plan_id == b.pk and (sub.period_end - sub.period_start).days >= 365
    assert BillingInvoice.objects.get(subscription=sub).currency == "USD"


def test_downgrade_checks_usage_and_waits_for_renewal(two_hotels):
    palm, owner, *_ = two_hotels
    big, small = make("big", 200), make("small", 100, max_branches=1)
    sub = billing.assign_plan(palm, big)
    from apps.tenants.models import Branch
    Branch.objects.create(tenant=palm, name="A", code="A")
    Branch.objects.create(tenant=palm, name="B", code="B")
    c = as_user(owner)
    refused = c.post("/api/v1/hotel/billing/plans/", {"plan": str(small.pk), "confirm": True}, format="json")
    assert refused.status_code == 400 and "branches in use" in str(refused.data)
    Branch.objects.filter(tenant=palm, code="B").delete()
    Branch.objects.filter(tenant=palm).exclude(code="A").delete()
    ok = c.post("/api/v1/hotel/billing/plans/", {"plan": str(small.pk), "confirm": True}, format="json")
    assert ok.status_code == 200
    sub.refresh_from_db()
    assert sub.plan_id == big.pk and sub.next_plan_id == small.pk
    sub.period_end = timezone.localdate()
    sub.save()
    billing.run_cycle()
    sub.refresh_from_db()
    assert sub.plan_id == small.pk and sub.next_plan_id is None
