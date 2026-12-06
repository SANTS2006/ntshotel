"""A hotel owner takes the hotel's own online takings out. The provider is always a double: nothing real is sent."""
from decimal import Decimal

import pytest

from apps.accounts.models import User
from apps.cashiering.testing import open_till
from apps.payments import monime, services as pay, withdrawals
from apps.payments.models import Payment, Withdrawal
from apps.reports.tests.test_phase10 import D, PW, _c, api, book, hotel  # noqa: F401  (fixtures)
from apps.reservations import services as rs

from .test_payouts import FakeMonime

pytestmark = pytest.mark.django_db
URL = "/api/v1/withdrawals/"


@pytest.fixture
def fake(monkeypatch, settings):
    settings.MONIME_ACCESS_TOKEN, settings.MONIME_SPACE_ID = "test-key", "test-space"
    double = FakeMonime()
    monkeypatch.setattr(monime, "_request", double)
    return double


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    out = []
    monkeypatch.setattr(withdrawals, "send_email", lambda to, subject, html, sender_name=None, **kw: out.append((to, subject)))
    return out


def ready(*args, account="fac-a", received="200", ci=10):
    h = hotel(*args)
    h["t"].currency = "SLE"
    h["t"].settings = {**h["t"].settings, "monime_withdrawals_enabled": True, "monime_financial_account_id": account}
    h["t"].save()
    h["admin"].set_password(PW)
    h["admin"].save()
    open_till(h["admin"])
    h["res"] = book(h, 0, ci, ci + 2)
    if Decimal(received):
        pay.record_manual_payment(h["res"], Decimal(received), "bank_transfer", user=h["admin"], external_reference="T")
        Payment.objects.filter(reservation=h["res"]).update(provider="monime", financial_account_id=account)
    return h


def ask(h, amount="150", key="k1", password=PW, user=None, **extra):
    return api(user or h["admin"]).post(URL, {"amount": amount, "provider_id": "m17", "phone": "+23276123456",
                                              "password": password, "idempotency_key": key, **extra}, format="json")


def available(h):
    return api(h["admin"]).get(URL + "summary/").json()["available"]


def test_sends_once_and_reduces_what_is_left(fake, mail, django_capture_on_commit_callbacks):
    h = ready()
    assert available(h) == "200.00"
    with django_capture_on_commit_callbacks(execute=True):
        r = ask(h)
    assert r.status_code == 201, r.content
    assert r.json()["status"] == "processing" and "password" not in r.json()
    assert mail and mail[0][0] == h["admin"].email
    sent = next(iter(fake.sent.values()))
    assert sent["source"] == {"financialAccountId": "fac-a"} and sent["amount"] == {"currency": "SLE", "value": 15000}
    assert ask(h).status_code == 200 and len(fake.sent) == 1          # the same request again
    assert ask(h, amount="1").status_code == 400                      # same key, different amount
    second = ask(h, amount="10", key="k2")
    assert second.status_code == 400 and "already being sent" in second.json()["error"]["detail"]
    assert available(h) == "50.00"
    fake.status = "completed"
    done = api(h["admin"]).post(f"{URL}{r.json()['id']}/sync/")
    assert done.json()["status"] == "completed"
    assert available(h) == "50.00"
    assert ask(h, amount="50.01", key="k3").status_code == 400


def test_a_failed_payout_gives_the_money_back_and_an_unknown_one_does_not(fake):
    h = ready()
    fake.error = monime.MonimeError("timeout")
    r = ask(h)
    assert r.json()["status"] == "sending"
    assert available(h) == "50.00"                    # unknown is never treated as not sent
    assert ask(h, amount="10", key="k2").status_code == 400
    fake.error = None
    fake.status = "failed"
    assert api(h["admin"]).post(f"{URL}{r.json()['id']}/sync/").json()["status"] == "failed"
    assert available(h) == "200.00"
    fake.error = monime.MonimeError("refused", definite=True)
    assert ask(h, key="k3").json()["status"] == "failed"


def test_only_money_from_this_account_and_not_owed_to_guests(fake):
    h = ready()
    Payment.objects.filter(reservation=h["res"]).update(financial_account_id="")  # paid before the hotel had one
    assert available(h) == "0.00"
    Payment.objects.filter(reservation=h["res"]).update(financial_account_id="fac-a")
    rs.cancel_reservation(h["res"], user=h["admin"])
    summary = api(h["admin"]).get(URL + "summary/").json()
    assert (summary["owed_to_guests"], summary["available"]) == ("200.00", "0.00")
    assert ask(h).status_code == 400 and not fake.sent


def test_needs_the_password_the_switch_and_a_well_formed_number(fake):
    h = ready()
    wrong = ask(h, password="not-it")
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "password_invalid"
    assert ask(h, phone="076123456").status_code == 400
    h["admin"].mfa_enabled = True
    h["admin"].save()
    assert ask(h).json()["error"]["code"] == "mfa_required"
    h["admin"].mfa_enabled = False
    h["admin"].save()
    h["t"].settings = {**h["t"].settings, "monime_withdrawals_enabled": False}
    h["t"].save()
    assert ask(h).status_code == 400
    assert api(h["admin"]).get(URL + "summary/").json()["enabled"] is False
    assert not fake.sent and not Withdrawal.objects.exists()


def test_only_the_hotels_own_owner(fake):
    h, other = ready(), ready("Hotel B", "hotel-b", "b@b.test", account="fac-b", received="0")
    made = ask(h).json()
    assert api(other["admin"]).get(URL).json()["results"] == []
    assert api(other["admin"]).get(f"{URL}{made['id']}/").status_code == 404
    assert api(other["admin"]).post(f"{URL}{made['id']}/sync/").status_code == 404
    manager = User.objects.create_user("gm@a.test", PW, tenant=h["t"], role=h["t"].roles.get(code="general_manager"))
    platform = User.objects.create_user("root@p.test", PW, is_platform_admin=True)
    for user in (manager, h["cust"], platform):
        assert api(user).get(URL).status_code == 403
        assert ask(h, key="x", user=user).status_code == 403
    h["admin"].branch = h["main"]
    h["admin"].save()
    assert ask(h, key="y").status_code == 403


def test_a_shared_account_is_refused(fake):
    h = ready()
    ready("Hotel B", "hotel-b", "b@b.test", account="fac-a", received="0")
    r = ask(h)
    assert r.status_code == 400 and "another hotel" in r.json()["error"]["detail"]


def test_only_the_platform_links_accounts_and_never_the_same_one_twice():
    h, other = hotel(), hotel("Hotel B", "hotel-b", "b@b.test")
    platform = User.objects.create_user("root@p.test", PW, is_platform_admin=True)
    url = f"/api/v1/tenants/{h['t'].pk}/payment-account/"
    body = {"financial_account_id": "fac-a", "withdrawals_enabled": True}
    assert api(h["admin"]).post(url, body, format="json").status_code == 403
    assert api(platform).post(url, {"withdrawals_enabled": True}, format="json").status_code == 400
    assert api(platform).post(url, body, format="json").status_code == 200
    again = api(platform).post(f"/api/v1/tenants/{other['t'].pk}/payment-account/", body, format="json")
    assert again.status_code == 400
    h["t"].refresh_from_db()
    assert h["t"].settings["monime_withdrawals_enabled"] is True and h["t"].settings["monime_payouts_enabled"] is False
    # the hotel cannot change it through its own settings
    api(h["admin"]).patch("/api/v1/hotel/settings/", {"monime_financial_account_id": "mine"}, format="json")
    h["t"].refresh_from_db()
    assert h["t"].settings["monime_financial_account_id"] == "fac-a"


def test_a_manager_cannot_hand_out_the_right_to_withdraw():
    from apps.accounts.models import Role
    from apps.hr.services import can_manage_role
    h = hotel()
    owner_role = h["t"].roles.get(code="tenant_admin")
    assert "payments.withdraw" in owner_role.permissions
    assert "payments.withdraw" not in h["t"].roles.get(code="general_manager").permissions
    custom = Role.objects.create(tenant=h["t"], code="custom-boss", name="Boss", permissions=["roles.manage"])
    boss = User.objects.create_user("boss@a.test", PW, tenant=h["t"], role=custom)
    assert not can_manage_role(boss, owner_role)
    assert can_manage_role(h["admin"], owner_role)
