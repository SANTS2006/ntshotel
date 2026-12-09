from datetime import timedelta

import pytest
from django.utils import timezone

from apps.notifications import email
from apps.tenants import billing
from apps.tenants.models import BillingInvoice, Plan, Subscription, Tenant

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    box = []
    monkeypatch.setattr(email.send_email_task, "delay", lambda *a, **k: box.append(a))
    return box


def plan(**kw):
    base = dict(name="Starter", code="starter", price=100, max_branches=1, max_staff=3, features=["restaurant"])
    base.update(kw)
    return Plan.objects.create(**base)


def test_only_the_platform_admin_manages_plans(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    body = {"name": "Pro", "code": "pro", "price": "250.00", "features": ["restaurant", "events"], "max_rooms": 20}
    assert as_user(owner).post("/api/v1/platform/plans/", body, format="json").status_code == 403
    assert as_user(admin).post("/api/v1/platform/plans/", body, format="json").status_code == 201
    assert as_user(admin).post("/api/v1/platform/plans/", {**body, "code": "x", "features": ["magic"]}, format="json").status_code == 400
    assert as_user(owner).get("/api/v1/platform/billing-invoices/").status_code == 403


def test_a_hotel_without_a_plan_is_not_limited(two_hotels):
    palm = two_hotels[0]
    billing.check_limit(palm, "branches")
    assert billing.plan_of(palm) is None


def test_limits_stop_extra_branches_and_staff(two_hotels):
    palm, owner, *_ = two_hotels
    p = plan(max_branches=1, max_staff=1)
    billing.assign_plan(palm, p)
    from apps.tenants.models import Branch
    Branch.objects.get_or_create(tenant=palm, code="MAIN", defaults={"name": "Main", "is_main": True})
    r = as_user(owner).post("/api/v1/branches/", {"name": "Second", "code": "SEC"}, format="json")
    assert r.status_code == 400 and "plan allows 1" in str(r.data)
    from rest_framework.exceptions import ValidationError
    from apps.tenants.services import create_staff_user
    with pytest.raises(ValidationError):
        create_staff_user(tenant=palm, email="n@x.test", full_name="N", role=owner.role)


def test_features_outside_the_plan_are_blocked(two_hotels):
    palm, owner, *_ = two_hotels
    billing.assign_plan(palm, plan(features=["restaurant"]))
    assert as_user(owner).get("/api/v1/venues/").status_code == 403
    assert "not part of your Starter plan" in str(as_user(owner).get("/api/v1/venues/").data)


def test_invoice_is_sent_paid_and_pdf_stays_private(two_hotels, outbox):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    made = c.post("/api/v1/platform/billing-invoices/", {"tenant": str(palm.pk), "amount": "50.00", "description": "Setup"}, format="json")
    assert made.status_code == 201 and made.data["number"].endswith("000001")
    iid = made.data["id"]
    assert as_user(owner).get("/api/v1/hotel/billing/").data["invoices"] == []  # drafts are not shown
    assert c.post(f"/api/v1/platform/billing-invoices/{iid}/send/").data["status"] == "sent"
    assert outbox and "hello@palm.test" == outbox[-1][0]
    assert len(as_user(owner).get("/api/v1/hotel/billing/").data["invoices"]) == 1
    assert as_user(owner).get(f"/api/v1/hotel/billing/invoices/{iid}/pdf/").status_code == 200
    assert as_user(reef_owner).get(f"/api/v1/hotel/billing/invoices/{iid}/pdf/").status_code == 404
    assert as_user(reef_owner).get("/api/v1/hotel/billing/").data["invoices"] == []
    paid = c.post(f"/api/v1/platform/billing-invoices/{iid}/mark-paid/", {"method": "bank_transfer", "reference": "TT-1"}, format="json")
    assert paid.data["status"] == "paid"
    assert c.post(f"/api/v1/platform/billing-invoices/{iid}/void/").status_code == 400


def test_cycle_invoices_then_suspends_until_paid(two_hotels):
    palm, owner, *_ = two_hotels
    sub = billing.assign_plan(palm, plan(price=100))
    today = timezone.localdate()
    sub.period_end = today
    sub.save()
    assert billing.run_cycle(today)["invoiced"] == 1
    assert billing.run_cycle(today)["invoiced"] == 0  # once per period
    inv = BillingInvoice.objects.get(tenant=palm)
    assert inv.status == "sent" and inv.amount == 100
    late = today + timedelta(days=billing.DUE_DAYS + 1)
    assert billing.run_cycle(late)["past_due"] == 1
    assert billing.run_cycle(late + timedelta(days=billing.grace_days() + 1))["suspended"] == 1
    palm.refresh_from_db()
    assert palm.status == Tenant.Status.SUSPENDED
    billing.mark_paid(inv, method="cash")
    palm.refresh_from_db()
    sub.refresh_from_db()
    assert palm.status == Tenant.Status.ACTIVE and sub.status == Subscription.Status.ACTIVE


def test_trial_then_cancel(two_hotels):
    palm = two_hotels[0]
    sub = billing.assign_plan(palm, plan(trial_days=14))
    assert sub.status == "trialing"
    sub.cancel_at_period_end = True
    sub.period_end = timezone.localdate()
    sub.save()
    billing.run_cycle()
    sub.refresh_from_db()
    assert sub.status == "cancelled" and not BillingInvoice.objects.exists()
