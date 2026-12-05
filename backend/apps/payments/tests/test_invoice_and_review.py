from decimal import Decimal
from unittest import mock

import pytest

from apps.frontdesk import services as fd
from apps.payments import monime, services
from apps.payments.invoice import invoice_content
from apps.payments.models import Payment
from apps.reservations import services as rs
from apps.reservations.models import Reservation

from .test_payments import D, api, book, fake_session, h, make_hotel, start  # noqa: F401  (h is a fixture)

pytestmark = pytest.mark.django_db


def invoice(user, res, mine=False):
    base = "/api/v1/my/bookings" if mine else "/api/v1/reservations"
    return api(user).get(f"{base}/{res.pk}/invoice/")


def test_invoice_follows_the_booking_from_pro_forma_to_final(h):
    res = book(h, online=False, ci=0, co=2)
    services.record_manual_payment(res, Decimal("50"), "cash", user=h["admin"])
    res.refresh_from_db()
    title, number, lines, totals = invoice_content(res)
    assert (title, number) == ("PRO FORMA INVOICE", f"PF-{res.reference}")
    assert lines[0][2] == "200.00" and totals[-1] == ["Balance due", "150.00"]

    fd.check_in(res, user=h["admin"])
    assert invoice_content(res)[0] == "INTERIM INVOICE"
    services.record_manual_payment(res, Decimal("150"), "cash", user=h["admin"])
    fd.check_out(res, user=h["admin"])
    title, number, lines, totals = invoice_content(res)
    assert (title, number) == ("INVOICE", "INV-000001")  # numbered at check-out
    assert ["Total", "200.00"] in totals and totals[-1] == ["Balance due", "0.00"]
    assert not any("Payment" in line[1] for line in lines)

    r = invoice(h["admin"], res)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_a_cancelled_booking_gets_a_statement(h):
    res = book(h, online=False)
    rs.cancel_reservation(res, user=h["admin"])
    res.refresh_from_db()
    title, _, lines, totals = invoice_content(res)
    assert title == "STATEMENT" and totals[-1][1] == "0.00"


def test_invoices_are_private(h):
    res = book(h, online=False)
    _, other_admin = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert invoice(other_admin, res).status_code == 404
    assert invoice(h["cust"], res, mine=True).status_code == 200
    stranger = type(h["cust"]).objects.create_user("s@x.test", "Pw-Strong-123!", tenant=h["t"], is_customer=True,
                                                   email_verified=True)
    assert invoice(stranger, res, mine=True).status_code == 404
    assert invoice(h["cust"], res).status_code == 403  # guests use their own address


def flagged_mismatch(h):
    res = book(h)
    payment, _ = start(res)
    session = fake_session(payment, value=1)
    with mock.patch.object(monime, "get_checkout_session", return_value=session):
        services.sync_monime_payment(payment)
    payment.refresh_from_db()
    return res, payment, session


def test_resolving_a_flagged_payment_records_the_decision_and_moves_no_money(h):
    res, payment, session = flagged_mismatch(h)
    url = f"/api/v1/payments/{payment.pk}/resolve-review/"
    receptionist = h["t"].roles.get(code="receptionist")
    desk = type(h["cust"]).objects.create_user("d@a.test", "Pw-Strong-123!", tenant=h["t"], role=receptionist,
                                               branch=h["main"])
    assert api(desk).post(url, {"resolution": "x"}).status_code == 403
    assert api(h["admin"]).post(url, {"resolution": "  "}).status_code == 400
    r = api(h["admin"]).post(url, {"resolution": "Checked with Monime; guest will pay again."})
    assert r.status_code == 200, r.data
    assert r.data["status"] == "failed" and not r.data["needs_review"] and r.data["review_resolution"]
    assert api(h["admin"]).post(url, {"resolution": "again"}).status_code == 400
    assert Reservation.objects.get(pk=res.pk).amount_paid == 0

    payment.refresh_from_db()
    with mock.patch.object(monime, "get_checkout_session", return_value=session):
        services.sync_monime_payment(payment)  # the same webhook again does not raise it a second time
    payment.refresh_from_db()
    assert not payment.needs_review and payment.status == "failed"
    again, _ = start(Reservation.objects.get(pk=res.pk))  # and the guest is not blocked from paying
    assert again.pk != payment.pk


def test_flagged_payments_come_first(h):
    _, payment, _ = flagged_mismatch(h)
    later = book(h, online=False, ci=10, co=12)
    services.record_manual_payment(later, Decimal("10"), "cash", user=h["admin"])
    rows = api(h["admin"]).get("/api/v1/payments/").data["results"]
    assert rows[0]["id"] == str(payment.pk) and Payment.objects.count() == 2
