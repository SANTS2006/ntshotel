from decimal import Decimal

import pytest

from apps.frontdesk import services as fd
from apps.payments import services
from apps.payments.invoice import invoice_content, issue_invoice, issued_pdf, net_credit, outstanding
from apps.payments.models import Invoice, InvoiceRecord
from apps.reservations import services as rs

from .test_payments import api, book, h, make_hotel  # noqa: F401  (h is a fixture)

pytestmark = pytest.mark.django_db


def stay(h, ci=0, co=2):
    res = book(h, online=False, ci=ci, co=co)
    services.record_manual_payment(res, Decimal("200"), "cash", user=h["admin"])
    res.refresh_from_db()
    fd.check_in(res, user=h["admin"])
    fd.check_out(res, user=h["admin"])
    res.refresh_from_db()
    return res


def test_numbers_run_without_gaps_and_are_issued_once(h):
    h["t"].settings = {**h["t"].settings, "invoice_prefix": "HA", "tax_registration_number": "TIN-123"}
    h["t"].save()
    first = stay(h)
    assert issue_invoice(first).number == "HA-000001"  # asking again returns the same one
    unfinished = book(h, online=False, ci=20, co=22)
    assert issue_invoice(unfinished) is None  # nothing is numbered before the charges are final
    rs.cancel_reservation(unfinished, user=h["admin"])  # free cancellation: no fee, no invoice
    second = book(h, online=False, ci=30, co=32)
    h["t"].settings = {**h["t"].settings, "cancellation_policy": {"free_days": 999, "fee_percent": 50}}
    h["t"].save()
    services.record_manual_payment(second, Decimal("100"), "cash", user=h["admin"])
    second.refresh_from_db()
    rs.cancel_reservation(second, user=h["admin"])
    assert list(Invoice.objects.order_by("sequence").values_list("number", "total")) == [
        ("HA-000001", Decimal("200.00")), ("HA-000002", Decimal("100.00"))]
    assert Invoice.objects.get(sequence=1).content["seller"]["tax_number"] == "TIN-123"


def test_issued_invoices_are_frozen(h):
    res = stay(h)
    invoice = Invoice.objects.get()
    h["t"].name = "Renamed Hotel"
    h["t"].save()
    assert issue_invoice(res).content["seller"]["name"] != "Renamed Hotel"
    with pytest.raises(PermissionError):
        invoice.save()
    with pytest.raises(PermissionError):
        invoice.delete()


def test_credit_notes_reduce_the_invoice_and_allow_a_replacement(h):
    res = stay(h)
    invoice = Invoice.objects.get()
    url = f"/api/v1/invoices/{invoice.pk}"
    assert api(h["admin"]).post(f"{url}/credit/", {"amount": "500", "reason": "x"}).status_code == 400
    assert api(h["admin"]).post(f"{url}/reissue/").status_code == 400  # still stands
    part = api(h["admin"]).post(f"{url}/credit/", {"amount": "50", "reason": "Overcharged"})
    assert part.status_code == 201, part.data
    assert part.data["number"] == "INV-CN-000001" and part.data["credits"] == "INV-000001"
    assert outstanding(invoice) == Decimal("150")
    assert ["Credit notes", "-50.00"] in invoice_content(res)[3]
    assert api(h["admin"]).post(f"{url}/credit/", {"amount": "150", "reason": "Void"}).status_code == 201
    assert issue_invoice(res) is None  # not replaced by a mere download
    again = api(h["admin"]).post(f"{url}/reissue/")
    assert again.status_code == 201 and again.data["number"] == "INV-000002"
    r = api(h["admin"]).get(f"/api/v1/invoices/{again.data['id']}/download/")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    res.refresh_from_db()
    assert res.amount_paid == Decimal("200")  # credit notes move no money


def test_invoices_stay_inside_the_hotel(h):
    stay(h)
    invoice = Invoice.objects.get()
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).get("/api/v1/invoices/").data["results"] == []
    assert api(other).get(f"/api/v1/invoices/{invoice.pk}/download/").status_code == 404
    assert api(other).post(f"/api/v1/invoices/{invoice.pk}/credit/", {"amount": "1", "reason": "x"}).status_code == 404
    assert api(h["cust"]).get("/api/v1/invoices/").status_code == 403


def pnl(h):
    from datetime import date
    today = str(date.today())
    r = api(h["admin"]).get("/api/v1/reports/profit-and-loss/", {"start": today, "end": today})
    assert r.status_code == 200, r.data
    return sum(Decimal(str(row[2])) for row in r.data["rows"] if row[0] == "Income")


def note(h, invoice, kind, amount):
    r = api(h["admin"]).post(f"/api/v1/invoices/{invoice.pk}/{kind}/", {"amount": amount, "reason": "Correction"})
    assert r.status_code == 201, r.data
    return r.data


def test_notes_change_profit_and_loss_and_replacements_restore_it(h):
    stay(h)
    invoice = Invoice.objects.get()
    start_income = pnl(h)
    note(h, invoice, "credit", "50")
    assert pnl(h) == start_income - 50
    note(h, invoice, "debit", "20")
    assert pnl(h) == start_income - 30
    note(h, invoice, "credit", "170")
    assert pnl(h) == start_income - 200
    api(h["admin"]).post(f"/api/v1/invoices/{invoice.pk}/reissue/")
    assert pnl(h) == start_income - 200 + 200  # the replacement states the same stay again


def test_a_credit_note_frees_money_that_can_be_refunded_once(h):
    res = stay(h)
    invoice = Invoice.objects.get()
    assert services.refundable_amount(res) == 0
    made = note(h, invoice, "credit", "50")
    assert services.refundable_amount(res) == Decimal("50")
    url = f"/api/v1/invoices/{made['id']}/refund/"
    body = {"amount": "60", "method": "bank_transfer", "reason": "Overcharged", "reference": "TX1"}
    assert api(h["admin"]).post(url, body).status_code == 400
    assert api(h["admin"]).post(url, {**body, "amount": "50"}).status_code == 201
    res.refresh_from_db()
    assert res.amount_paid == Decimal("150") and services.refundable_amount(res) == 0
    assert api(h["admin"]).post(url, {**body, "amount": "1"}).status_code == 400
    assert invoice_content(res)[3][-1] == ["Balance due", "0.00"]


def test_a_debit_note_can_be_paid_after_check_out(h):
    res = stay(h)
    note(h, Invoice.objects.get(), "debit", "30")
    assert net_credit(res) == Decimal("-30")
    payment, _ = services.record_manual_payment(res, Decimal("30"), "cash", user=h["admin"])
    assert not payment.needs_review
    res.refresh_from_db()
    assert invoice_content(res)[3][-1] == ["Balance due", "0.00"] and services.refundable_amount(res) == 0


def test_only_one_original_is_ever_produced(h):
    stay(h)
    invoice = Invoice.objects.get()
    issued_pdf(invoice, user=h["admin"])
    record = InvoiceRecord.objects.get()
    taken = record.original_taken_at
    assert taken
    issued_pdf(invoice)
    record.refresh_from_db()
    assert record.original_taken_at == taken
    url = f"/api/v1/invoices/{invoice.pk}/fiscal-reference/"
    assert api(h["admin"]).post(url, {"reference": "ECR-99"}).data["fiscal_reference"] == "ECR-99"
    assert api(h["admin"]).post(url, {"reference": "ECR-100"}).status_code == 400
