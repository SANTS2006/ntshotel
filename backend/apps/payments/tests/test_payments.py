import base64
import hashlib
import hmac
import json
import time
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.payments import monime, services
from apps.payments.models import Payment, Receipt, WebhookEvent
from apps.reservations import services as rs
from apps.reservations.models import Guest, Reservation
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db
D = lambda n: date.today() + timedelta(days=n)  # noqa: E731
PW = "Pw-Strong-123!"


def api(u=None):
    c = APIClient()
    if u:
        c.force_authenticate(u)
    return c


@pytest.fixture
def h():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    t.currency = "SLE"
    t.settings = {**t.settings, "online_payments_enabled": True}
    t.save()
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price="100.00")
    room = Room.objects.create(tenant=t, branch=main, category=cat, number="1")
    cust = User.objects.create_user("c@x.test", PW, tenant=t, is_customer=True, email_verified=True)
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Cus", email="c@x.test", user=cust)
    open_till(admin)
    return dict(t=t, admin=admin, main=main, room=room, cust=cust, guest=guest)


def book(h, online=True, ci=1, co=3):
    return rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["room"]}],
                                 check_in=D(ci), check_out=D(co), adults=1, source="online" if online else "walk_in", online=online)


def fake_session(payment_or_none=None, status="completed", value=None, reference=None, currency="SLE"):
    p = payment_or_none
    return {"id": p.provider_session_id, "status": status, "reference": reference or p.reference, "orderNumber": "ORD-1",
            "lineItems": {"data": [{"quantity": 1, "price": {"currency": currency, "value": value or monime.to_minor(p.amount)}}]}}


def start(res):
    with mock.patch.object(monime, "_request", return_value={"id": "chk-abc123", "redirectUrl": "https://checkout.monime.io/x"}) as req:
        return services.start_online_payment(res), req


def signed(body: dict, t=None, secret=None):
    raw = json.dumps(body).encode()
    t = str(int(t or time.time()))
    sig = base64.b64encode(hmac.new((secret or settings.MONIME_WEBHOOK_SECRET).encode(), t.encode() + b"_" + raw, hashlib.sha256).digest()).decode()
    return raw, f"t={t},v1={sig}"


def post_hook(raw, header):
    return APIClient().post("/api/v1/webhooks/monime/", raw, content_type="application/json", HTTP_MONIME_SIGNATURE=header)


EVENT = {"apiVersion": "caph.2025-08-23", "event": {"id": "wke-1", "name": "checkout_session.completed", "timestamp": "1"},
         "object": {"id": "chk-abc123", "type": "checkout_session"}, "data": {}}


def test_start_payment_request_shape_amount_and_no_duplicates(h):
    h["t"].settings = {**h["t"].settings, "deposit_percent": 30}
    h["t"].save()
    res = book(h)
    payment, req = start(res)
    assert payment.amount == Decimal("60.00") and payment.status == "pending"   # 30% of 200, decided server-side
    body = req.call_args.kwargs["json"]
    assert body["lineItems"][0]["price"] == {"currency": "SLE", "value": 6000}
    assert body["reference"] == payment.reference and req.call_args.kwargs["idempotency_key"] == payment.id.hex
    again, req2 = start(res)
    assert again.pk == payment.pk and not req2.called                          # reused, no second checkout


def test_signature_verification():
    raw, header = signed(EVENT)
    assert monime.verify_signature(raw, header)
    assert not monime.verify_signature(raw + b" ", header)
    assert not monime.verify_signature(raw, signed(EVENT, secret="x" * 32)[1])
    assert not monime.verify_signature(raw, signed(EVENT, t=time.time() - 301)[1])
    assert not monime.verify_signature(raw, signed(EVENT, t=time.time() + 120)[1])
    assert not monime.verify_signature(raw, "")


def test_webhook_verifies_with_provider_confirms_once_and_issues_receipt(h):
    res = book(h)
    payment, _ = start(res)
    raw, header = signed(EVENT)
    assert post_hook(raw, "t=1,v1=bad").status_code == 401
    with mock.patch.object(monime, "get_checkout_session", return_value=fake_session(payment)) as get:
        assert post_hook(raw, header).status_code == 200
        assert post_hook(raw, header).data["status"] == "duplicate"            # replay ignored
        services.sync_monime_payment(payment)                                  # reconciliation is harmless
    res.refresh_from_db()
    payment.refresh_from_db()
    assert payment.status == "completed" and res.status == "confirmed" and res.amount_paid == Decimal("200.00")
    assert res.hold_expires_at is None and Receipt.objects.filter(payment=payment).count() == 1
    assert get.called and WebhookEvent.objects.count() == 1


def test_webhook_payload_is_not_trusted(h):
    res = book(h)
    payment, _ = start(res)
    claim = {**EVENT, "data": {"status": "completed"}}                          # body says paid...
    with mock.patch.object(monime, "get_checkout_session", return_value=fake_session(payment, status="pending")):
        assert post_hook(*signed(claim)).status_code == 200
    payment.refresh_from_db()
    assert payment.status == "pending" and Reservation.objects.get(pk=res.pk).amount_paid == 0   # ...provider says no


@pytest.mark.parametrize("override", [{"value": 100}, {"reference": "PAY-OTHER"}, {"currency": "USD"}])
def test_amount_or_reference_mismatch_is_flagged_not_applied(h, override):
    res = book(h)
    payment, _ = start(res)
    with mock.patch.object(monime, "get_checkout_session", return_value=fake_session(payment, **override)):
        services.sync_monime_payment(payment)
    payment.refresh_from_db()
    assert payment.status == "pending" and payment.needs_review
    assert Reservation.objects.get(pk=res.pk).amount_paid == 0


def test_provider_outage_asks_for_retry_and_does_not_consume_event(h):
    start(book(h))
    with mock.patch.object(monime, "get_checkout_session", side_effect=monime.MonimeError("down")):
        assert post_hook(*signed(EVENT)).status_code == 503
    assert WebhookEvent.objects.count() == 0


def test_money_after_expiry_is_flagged_for_review(h):
    res = book(h)
    payment, _ = start(res)
    Reservation.objects.filter(pk=res.pk).update(hold_expires_at=res.created_at - timedelta(minutes=1))
    rs.expire_stale_holds()
    with mock.patch.object(monime, "get_checkout_session", return_value=fake_session(payment)):
        services.sync_monime_payment(payment)
    payment.refresh_from_db()
    assert payment.status == "completed" and payment.needs_review
    assert Reservation.objects.get(pk=res.pk).status == "expired"              # not silently revived


def test_manual_payment_idempotency_reference_and_deposit_status(h):
    res = book(h, online=False)
    p1, c1 = services.record_manual_payment(res, Decimal("50"), "cash", user=h["admin"], idempotency_key="k")
    p2, c2 = services.record_manual_payment(res, Decimal("50"), "cash", user=h["admin"], idempotency_key="k")
    assert p1.pk == p2.pk and c1 and not c2 and Payment.objects.count() == 1
    with pytest.raises(services.BookingError):
        services.record_manual_payment(res, Decimal("60"), "cash", user=h["admin"], idempotency_key="k")
    with pytest.raises(services.BookingError, match="reference"):
        services.record_manual_payment(res, Decimal("10"), "bank_transfer", user=h["admin"])
    res.refresh_from_db()
    assert res.status == "partially_paid" and res.amount_paid == Decimal("50.00")
    with pytest.raises(PermissionError):
        p1.delete()


def test_folio_payment_creates_record_and_reversal_marks_it(h):
    res = fd.check_in(book(h, online=False, ci=0, co=1), user=h["admin"])
    p, _ = services.record_manual_payment(res, Decimal("100"), "cash", user=h["admin"])
    assert p.folio_line is not None and res.folio.balance == 0
    fd.reverse_line(p.folio_line, reason="wrong guest", user=h["admin"])
    p.refresh_from_db()
    assert p.status == "reversed" and res.folio.balance == Decimal("100.00")


def test_cashier_sees_only_own_payments_and_tenant_isolation(h):
    res = book(h, online=False)
    mk = lambda e, role: User.objects.create_user(e, PW, tenant=h["t"], role=h["t"].roles.get(code=role))  # noqa: E731
    c1, c2, acct = mk("c1@a.test", "cashier"), mk("c2@a.test", "cashier"), mk("ac@a.test", "accountant")
    open_till(c1), open_till(c2)
    body = {"reservation": str(res.id), "amount": "20.00", "method": "cash", "idempotency_key": "a1"}
    r = api(c1).post("/api/v1/payments/", body, format="json")
    assert r.status_code == 201, r.data
    api(c2).post("/api/v1/payments/", {**body, "idempotency_key": "a2"}, format="json")
    assert api(c1).get("/api/v1/payments/").data["count"] == 1
    assert api(c2).get(f"/api/v1/payments/{r.data['id']}/").status_code == 404
    assert api(c2).get(f"/api/v1/payments/{r.data['id']}/receipt/").status_code == 404
    assert api(acct).get("/api/v1/payments/").data["count"] == 2
    assert api(acct).post("/api/v1/payments/", {**body, "idempotency_key": "a3"}, format="json").status_code == 403
    pdf = api(c1).get(f"/api/v1/payments/{r.data['id']}/receipt/")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    tb, ab = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(ab).get("/api/v1/payments/").data["count"] == 0
    assert api(ab).post("/api/v1/payments/", {**body, "idempotency_key": "z"}, format="json").status_code == 404


def test_customer_pays_only_own_booking_and_gets_own_receipt(h):
    res = book(h)
    other = User.objects.create_user("o@x.test", PW, tenant=h["t"], is_customer=True, email_verified=True)
    assert api(other).post(f"/api/v1/my/bookings/{res.id}/pay/").status_code == 404
    with mock.patch.object(monime, "_request", return_value={"id": "chk-abc123", "redirectUrl": "https://checkout.monime.io/x"}):
        r = api(h["cust"]).post(f"/api/v1/my/bookings/{res.id}/pay/", {"amount": "0.01"}, format="json")
    assert r.status_code == 201 and r.data["amount"] == "200.00"
    payment = Payment.objects.get()
    back = api().get(f"/api/v1/payments/monime/return/{payment.reference}/")
    assert back.status_code == 303 and Payment.objects.get().status == "pending"   # redirect proves nothing
    with mock.patch.object(monime, "get_checkout_session", return_value=fake_session(payment)):
        services.sync_monime_payment(payment)
    rid = Receipt.objects.get().id
    assert api(h["cust"]).get(f"/api/v1/my/receipts/{rid}/").status_code == 200
    assert api(other).get(f"/api/v1/my/receipts/{rid}/").status_code == 404


def test_online_payments_can_be_disabled(h):
    h["t"].settings = {**h["t"].settings, "online_payments_enabled": False}
    h["t"].save()
    with pytest.raises(services.BookingError):
        services.start_online_payment(book(h))
