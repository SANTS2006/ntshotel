"""Monime is always faked here: no test sends money or reaches the network."""
from decimal import Decimal

import pytest
import requests

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.payments import monime, payouts
from apps.payments import services as pay
from apps.payments.models import BookingRefund, Payment, RefundPayout
from apps.reservations import services as rs

from .test_refunds_and_pricing import _c, api, book, h  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db
URL = "/api/v1/refund-payouts/"


class FakeMonime:
    def __init__(self):
        self.sent, self.status, self.error = {}, "processing", None

    def __call__(self, method, path, *, idempotency_key=None, json=None, tenant=None):
        if self.error:
            raise self.error
        if method == "POST":
            key = "pyt-" + idempotency_key[:10]
            self.sent.setdefault(key, json)  # same key, same payout
        else:
            key = path.rsplit("/", 1)[1]
        return {"id": key, "status": self.status, "failureDetail": {"code": "fund_insufficient"}, **self.sent[key]}


@pytest.fixture
def fake(monkeypatch):
    double = FakeMonime()
    monkeypatch.setattr(monime, "_request", double)
    return double


@pytest.fixture
def online(h):
    """A cancelled booking (no fee: more than a week ahead) with 200 received through Monime."""
    h["t"].currency = "SLE"
    h["t"].settings = {**h["t"].settings, "monime_payouts_enabled": True, "monime_financial_account_id": "fac-hotel-a"}
    h["t"].save()
    res = book(h, ci=20, co=22)
    pay.record_manual_payment(res, Decimal("200"), "bank_transfer", user=h["admin"], external_reference="TX")
    Payment.objects.filter(reservation=res).update(provider="monime")
    h["res"] = rs.cancel_reservation(res, user=h["admin"])
    h["second"] = User.objects.create_user("gm@a.test", "Pw-Strong-123!", tenant=h["t"],
                                           role=h["t"].roles.get(code="general_manager"))
    return h


def ask(h, user=None, amount="200", phone="+23276123456"):
    return api(user or h["admin"]).post(URL, {"reservation": str(h["res"].pk), "amount": amount, "provider_id": "m17",
                                              "phone": phone, "reason": "cancelled"}, format="json")


def approve(h, payout_id, user=None):
    return api(user or h["second"]).post(f"{URL}{payout_id}/approve/")


def test_two_people_send_once_and_the_refund_is_recorded_only_on_completion(online, fake):
    h = online
    made = ask(h)
    assert made.status_code == 201, made.data
    assert ask(h, amount="1").status_code == 400                      # one at a time
    assert pay.refundable_amount(h["res"]) == Decimal("0.00")         # reserved: no second refund by hand
    assert approve(h, made.data["id"], h["admin"]).status_code == 400  # not your own
    assert not fake.sent
    sent = approve(h, made.data["id"])
    assert sent.status_code == 200 and sent.data["status"] == "processing", sent.data
    body = next(iter(fake.sent.values()))
    assert body["amount"] == {"currency": "SLE", "value": 20000}
    assert body["source"] == {"financialAccountId": "fac-hotel-a"}
    assert not BookingRefund.objects.exists()
    assert approve(h, made.data["id"]).status_code == 400 and len(fake.sent) == 1

    fake.status = "completed"
    for _ in range(2):  # webhook and reconciliation may both report it
        assert api(h["admin"]).post(f"{URL}{made.data['id']}/sync/").data["status"] == "completed"
    refund = BookingRefund.objects.get()
    assert (refund.amount, refund.method) == (Decimal("200.00"), "mobile_money")
    h["res"].refresh_from_db()
    assert h["res"].status == "refunded" and h["res"].amount_paid == 0


def test_refusal_frees_the_money_but_an_unknown_outcome_does_not(online, fake):
    h = online
    first = ask(h).data["id"]
    fake.error = monime.MonimeError("no", definite=True)
    assert approve(h, first).data["status"] == "failed"
    assert pay.refundable_amount(h["res"]) == Decimal("200.00")

    second = ask(h).data["id"]
    fake.error = monime.MonimeError("timeout")
    assert approve(h, second).data["status"] == "sending"
    assert pay.refundable_amount(h["res"]) == Decimal("0.00")
    fake.error = None
    assert api(h["admin"]).post(f"{URL}{second}/sync/").data["status"] == "processing"
    fake.status = "failed"
    done = api(h["admin"]).post(f"{URL}{second}/sync/").data
    assert (done["status"], done["failure_code"]) == ("failed", "fund_insufficient")
    assert not BookingRefund.objects.exists()


def test_old_unknown_payout_is_never_resent_and_links_only_to_itself(online, fake):
    h = online
    pid = ask(h).data["id"]
    fake.error = monime.MonimeError("timeout")
    approve(h, pid)
    fake.error = None
    RefundPayout.objects.filter(pk=pid).update(sent_at=RefundPayout.objects.get(pk=pid).sent_at - payouts.RETRY_WINDOW)
    assert api(h["admin"]).post(f"{URL}{pid}/sync/").status_code == 400 and not fake.sent
    amount = {"currency": "SLE", "value": 20000}
    fake.sent["pyt-other"] = {"amount": amount, "metadata": {"refundPayout": "x"}}
    assert api(h["admin"]).post(f"{URL}{pid}/link/", {"provider_payout_id": "pyt-other"}).status_code == 400
    fake.sent["pyt-mine"] = {"amount": amount, "metadata": {"refundPayout": pid.replace("-", "")}}
    fake.status = "completed"
    assert api(h["admin"]).post(f"{URL}{pid}/link/", {"provider_payout_id": "pyt-mine"}).data["status"] == "completed"


def test_limits_permissions_and_isolation(online, fake):
    h = online
    assert ask(h, amount="201").status_code == 400
    assert ask(h, phone="076123456").status_code == 400
    assert ask(h, user=h["desk"]).status_code == 403
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert ask(h, user=other).status_code == 404
    made = ask(h).data["id"]
    assert approve(h, made, other).status_code == 404
    assert api(h["admin"]).post(f"{URL}{made}/cancel/").data["status"] == "cancelled"
    # money that did not come through Monime cannot be sent out through it
    Payment.objects.filter(reservation=h["res"]).update(provider="manual")
    assert ask(h).status_code == 400
    Payment.objects.filter(reservation=h["res"]).update(provider="monime")
    h["t"].settings = {**h["t"].settings, "monime_payouts_enabled": False}
    h["t"].save()
    assert ask(h).status_code == 400
    assert api(h["admin"]).patch("/api/v1/hotel/settings/", {"monime_payouts_enabled": True}, format="json").status_code == 200
    assert ask(h).status_code == 400 and not fake.sent  # a hotel cannot switch it on itself


def test_only_a_clear_refusal_counts_as_not_sent(monkeypatch, settings):
    settings.MONIME_ACCESS_TOKEN, settings.MONIME_SPACE_ID = "k", "spc-x"

    def respond(code):
        def request(*args, **kwargs):
            response = requests.Response()
            response.status_code = code
            return response
        return request

    for code, definite in ((400, True), (403, True), (409, False), (429, False), (500, False)):
        monkeypatch.setattr(requests, "request", respond(code))
        with pytest.raises(monime.MonimeError) as caught:
            monime.get_payout("pyt-1")
        assert caught.value.definite is definite, code
