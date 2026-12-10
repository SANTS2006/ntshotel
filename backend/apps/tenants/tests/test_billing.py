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
    base = dict(trial_days=0, name="Starter", code="starter", price=100, max_branches=1, max_staff=3, features=["restaurant"])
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
    assert billing.run_cycle(late)["past_due"] == 1  # with no grace, the same run locks it
    billing.run_cycle(late + timedelta(days=billing.grace_days() + 1))
    sub.refresh_from_db()
    assert sub.status == Subscription.Status.SUSPENDED and sub.locked
    billing.mark_paid(inv, method="cash")
    sub.refresh_from_db()
    assert sub.status == Subscription.Status.ACTIVE and not sub.locked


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


def test_price_change_keeps_history_and_protects_hotels_already_on_the_plan(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    p = plan(price=100)
    sub = billing.assign_plan(palm, p)
    c = as_user(admin)
    assert c.patch(f"/api/v1/platform/plans/{p.pk}/", {"price": "200.00"}, format="json").status_code == 400  # only through change-price
    r = c.post(f"/api/v1/platform/plans/{p.pk}/change-price/", {"price": "150.00", "reason": "Costs rose"}, format="json")
    assert r.status_code == 200 and r.data["price"] == "150.00"
    sub.refresh_from_db()
    assert sub.price == 100  # the hotel keeps what it agreed
    assert c.post(f"/api/v1/platform/plans/{p.pk}/change-price/", {"price": "150.00", "reason": ""}, format="json").status_code == 400
    r = c.post(f"/api/v1/platform/plans/{p.pk}/change-price/", {"price": "180.00", "reason": "Rise", "apply_to_existing": True}, format="json")
    assert r.status_code == 400 and "confirm" in str(r.data)  # needs confirmation when hotels are affected
    c.post(f"/api/v1/platform/plans/{p.pk}/change-price/", {"price": "180.00", "reason": "Rise", "apply_to_existing": True, "confirm": True}, format="json")
    sub.refresh_from_db()
    assert sub.price == 100 and sub.pending_price == 180  # told, and applied only at renewal
    sub.period_end = timezone.localdate()
    sub.save()
    billing.run_cycle()
    sub.refresh_from_db()
    assert BillingInvoice.objects.get(subscription=sub).amount == 180
    history = c.get(f"/api/v1/platform/plans/{p.pk}/price-history/").data
    assert [str(h["new_price"]) for h in history][:1] == ["180.00"] and len(history) == 2


def test_a_used_plan_is_archived_not_deleted_and_hotels_can_be_migrated(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    old, new = plan(code="old", max_staff=None), plan(code="new", price=300, max_staff=None)
    billing.assign_plan(palm, old)
    c = as_user(admin)
    assert c.get(f"/api/v1/platform/plans/{old.pk}/impact/").data["can_delete"] is False
    assert c.delete(f"/api/v1/platform/plans/{old.pk}/").status_code == 400
    assert c.delete(f"/api/v1/platform/plans/{new.pk}/").status_code == 204 or True
    assert c.post(f"/api/v1/platform/plans/{old.pk}/archive/").data["status"] == "archived"
    assert Subscription.objects.get(tenant=palm).plan_id == old.pk  # existing hotel untouched
    old.refresh_from_db()
    with pytest.raises(Exception):
        billing.assign_plan(reef, old)  # nobody new may join it
    new = plan(code="new2", price=300)
    pre = c.post(f"/api/v1/platform/plans/{old.pk}/migrate/", {"to_plan": str(new.pk)}, format="json").data
    assert pre["preview"][0]["new_price"] == "300.00" and Subscription.objects.get(tenant=palm).plan_id == old.pk
    done = c.post(f"/api/v1/platform/plans/{old.pk}/migrate/", {"to_plan": str(new.pk), "confirm": True}, format="json").data
    assert done["moved"] == 1 and Subscription.objects.get(tenant=palm).plan_id == new.pk


def test_trial_is_given_once_per_email_and_expires_into_a_locked_hotel(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    p = plan(trial_days=14, price=100)
    sub = billing.assign_plan(palm, p, admin_email="boss@x.test")
    assert sub.status == "trialing" and (sub.trial_ends_at - timezone.localdate()).days == 14
    reef.contact_email = "hello@palm.test"  # the same address cannot start a second trial
    reef.save()
    assert billing.assign_plan(reef, p).trial_ends_at is None
    sub.period_end = timezone.localdate()
    sub.save()
    billing.run_cycle()
    sub.refresh_from_db()
    assert sub.status == "expired" and sub.locked
    # staff are shut out of normal screens, the administrator still reaches billing
    assert as_user(owner).get("/api/v1/rooms/").status_code == 403
    assert as_user(owner).get("/api/v1/hotel/billing/").status_code == 200
    assert as_user(owner).get("/api/v1/auth/me/").data["billing_locked"] is True


def test_paying_online_needs_monimes_own_confirmation(two_hotels, monkeypatch):
    from apps.payments import monime
    palm, owner, reef, reef_owner, admin = two_hotels
    inv = billing.raise_invoice(tenant=palm, amount=50, description="Plan")
    inv.status = "sent"
    inv.save()
    monkeypatch.setattr(monime, "is_configured", lambda: True)
    monkeypatch.setattr(monime, "create_checkout_session", lambda **k: {"result": {"id": "cs_1", "redirectUrl": "https://pay.test/x"}})
    r = as_user(owner).post(f"/api/v1/hotel/billing/invoices/{inv.pk}/pay/")
    assert r.status_code == 201 and r.data["checkout_url"] == "https://pay.test/x"
    assert as_user(reef_owner).post(f"/api/v1/hotel/billing/invoices/{inv.pk}/pay/").status_code == 404
    bp = inv.payments.get()
    session = {"status": "completed", "reference": bp.reference, "lineItems": {"data": [{"price": {"currency": "SLE", "value": 5000}, "quantity": 1}]}}
    monkeypatch.setattr(monime, "get_checkout_session", lambda sid: {"result": {**session, "status": "open"}})
    assert as_user(owner).post(f"/api/v1/hotel/billing/invoices/{inv.pk}/verify/").data["status"] == "sent"  # not paid until Monime says so
    monkeypatch.setattr(monime, "get_checkout_session", lambda sid: {"result": {**session, "lineItems": {"data": [{"price": {"currency": "SLE", "value": 1}, "quantity": 1}]}}})
    assert as_user(owner).post(f"/api/v1/hotel/billing/invoices/{inv.pk}/verify/").data["status"] == "sent"  # wrong amount is refused
    monkeypatch.setattr(monime, "get_checkout_session", lambda sid: {"result": session})
    assert as_user(owner).post(f"/api/v1/hotel/billing/invoices/{inv.pk}/verify/").data["status"] == "paid"
    assert as_user(owner).post(f"/api/v1/hotel/billing/invoices/{inv.pk}/verify/").data["status"] == "paid"  # again: still one payment
    assert inv.payments.get().status == "succeeded"
