from decimal import Decimal

import pytest
from django.test import override_settings

from apps.payments import monime
from apps.tenants import billing
from apps.tenants.models import BillingPayment, Plan, PlatformWithdrawal

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db
BODY = {"amount": "40.00", "provider_id": "m17", "phone": "+23276123456", "password": "A-long-pass-2026!", "idempotency_key": "k1"}


def revenue(palm, amount=100):
    plan = Plan.objects.create(name="P", code="p", price=amount, trial_days=0)
    billing.assign_plan(palm, plan)
    inv = billing.raise_invoice(tenant=palm, amount=amount, description="x", subscription=palm.subscription)
    BillingPayment.objects.create(invoice=inv, tenant=palm, reference="SUB-1", amount=amount, currency="SLE", status="succeeded")


@pytest.fixture
def payouts(monkeypatch):
    sent = []
    monkeypatch.setattr(monime, "is_configured", lambda: True)
    monkeypatch.setattr(monime, "create_payout", lambda **k: sent.append(k) or {"id": "po_1", "status": "processing", "amount": {"currency": "SLE", "value": 4000},
                                                                          "metadata": {"platformWithdrawal": k["payout"].id.hex}})
    return sent


def test_only_super_or_finance_move_platform_money_and_never_beyond_the_balance(two_hotels, payouts):
    palm, owner, reef, reef_owner, admin = two_hotels
    revenue(palm, 100)
    with override_settings(PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID="fa-platform"):
        c = as_user(admin)
        assert as_user(owner).post("/api/v1/platform/withdrawals/", BODY, format="json").status_code == 403
        assert c.get("/api/v1/platform/withdrawals/summary/").data["available"] == "100.00"
        assert c.post("/api/v1/platform/withdrawals/", {**BODY, "password": "wrong"}, format="json").status_code == 403
        assert c.post("/api/v1/platform/withdrawals/", {**BODY, "amount": "500.00", "idempotency_key": "k0"}, format="json").status_code == 400
        r = c.post("/api/v1/platform/withdrawals/", BODY, format="json")
        assert r.status_code == 201 and len(payouts) == 1 and payouts[0]["financial_account_id"] == "fa-platform"
        assert c.post("/api/v1/platform/withdrawals/", BODY, format="json").status_code == 200 and len(payouts) == 1  # same key: once
        assert c.post("/api/v1/platform/withdrawals/", {**BODY, "idempotency_key": "k2"}, format="json").status_code == 400  # one at a time
        assert Decimal(c.get("/api/v1/platform/withdrawals/summary/").data["available"]) == 60
        admin.platform_role = "admin"
        admin.save()
        assert as_user(admin).get("/api/v1/platform/withdrawals/summary/").status_code == 403  # an ordinary administrator may not


def test_hotel_money_account_cannot_be_the_platform_source(two_hotels, payouts):
    palm, owner, reef, reef_owner, admin = two_hotels
    revenue(palm, 100)
    palm.settings = {**palm.settings, "monime_financial_account_id": "fa-same"}
    palm.save()
    with override_settings(PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID="fa-same"):
        assert as_user(admin).post("/api/v1/platform/withdrawals/", BODY, format="json").status_code == 400
    assert not payouts and not PlatformWithdrawal.objects.exists()


def test_roles_limit_what_platform_staff_can_change(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    support = type(admin).objects.create_superuser("s@x.test", "A-long-pass-2026!", full_name="S")
    support.platform_role = "support"
    support.save()
    body = {"name": "Pro", "code": "pro", "price": "10.00"}
    assert as_user(support).get("/api/v1/platform/plans/").status_code == 200
    assert as_user(support).post("/api/v1/platform/plans/", body, format="json").status_code == 403
    r = as_user(admin).patch(f"/api/v1/platform/admins/{support.pk}/", {"platform_role": "finance"}, format="json")
    assert r.status_code == 200
    support.refresh_from_db()
    assert as_user(support).post("/api/v1/platform/plans/", body, format="json").status_code == 403  # finance does not edit plans
    assert as_user(support).post("/api/v1/platform/billing-invoices/", {"tenant": str(palm.pk), "amount": "5.00", "description": "x"}, format="json").status_code == 201
    assert as_user(admin).patch(f"/api/v1/platform/admins/{admin.pk}/", {"platform_role": "support"}, format="json").status_code == 400
