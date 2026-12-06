"""Guests are emailed about their bookings; dates can be changed and repriced; terms are shown and accepted."""
from decimal import Decimal

import pytest

from apps.audit_logs.models import AuditLog
from apps.cashiering.testing import open_till
from apps.payments import services as pay
from apps.reports.tests.test_phase10 import D, _c, api, book, hotel  # noqa: F401  (fixtures)
from apps.reservations import emails
from apps.reservations.models import Reservation

pytestmark = pytest.mark.django_db


@pytest.fixture
def mail(monkeypatch):
    out = []
    monkeypatch.setattr(emails, "send_email", lambda to, subject, html, sender_name=None, **kw: out.append((to, subject, html)))
    return out


def ready(*args):
    h = hotel(*args)
    h["guest"].email, h["guest"].full_name = "guest@x.test", "A <b>Guest</b>"
    h["guest"].save()
    return h


def change_url(res, quote=False):
    return f"/api/v1/reservations/{res.pk}/change{'-quote' if quote else ''}/"


def test_confirmation_cancellation_and_refund_are_emailed(mail, django_capture_on_commit_callbacks):
    h = ready()
    open_till(h["admin"])
    with django_capture_on_commit_callbacks(execute=True):
        res = book(h, 0, 3, 5)
    assert mail[-1][0] == "guest@x.test" and "confirmed" in mail[-1][1] and res.reference in mail[-1][2]
    assert "&lt;b&gt;" in mail[-1][2] and "<b>Guest" not in mail[-1][2]
    pay.record_manual_payment(res, res.total, "cash", user=h["admin"])
    with django_capture_on_commit_callbacks(execute=True):
        assert api(h["admin"]).post(f"/api/v1/reservations/{res.pk}/cancel/", {}, format="json").status_code == 200
    assert "cancelled" in mail[-1][1]
    with django_capture_on_commit_callbacks(execute=True):
        pay.refund_booking(res, amount=Decimal("10"), method="cash", reason="agreed", user=h["admin"])
    assert "refund" in mail[-1][1] and "10" in mail[-1][2] and len(mail) == 3


def test_changing_dates_reprices_only_new_nights(mail, django_capture_on_commit_callbacks):
    h = ready()
    open_till(h["admin"])
    res = book(h, 0, 3, 5)
    pay.record_manual_payment(res, res.total, "cash", user=h["admin"])
    h["cat"].base_price = Decimal("150.00")
    h["cat"].save()
    body = {"check_out": str(D(6))}
    q = api(h["admin"]).post(change_url(res, quote=True), body, format="json")
    assert q.status_code == 200, q.content
    assert (q.json()["old_total"], q.json()["new_total"], q.json()["balance"]) == ("200.00", "350.00", "150.00")
    stale = api(h["admin"]).post(change_url(res), {**body, "expected_total": "1"}, format="json")
    assert stale.status_code == 409
    with django_capture_on_commit_callbacks(execute=True):
        r = api(h["admin"]).post(change_url(res), {**body, "expected_total": "350.00"}, format="json")
    assert r.status_code == 200, r.content
    assert (r.json()["total"], r.json()["nights"], r.json()["status"]) == ("350.00", 3, "partially_paid")
    assert "changed" in mail[-1][1]
    log = AuditLog.objects.get(action="reservation.changed")
    assert log.previous_values["total"] == "200.00" and log.new_values["total"] == "350.00"
    # shorter than what was paid: the difference can be given back
    r = api(h["admin"]).post(change_url(res), {"check_out": str(D(4))}, format="json")
    assert r.status_code == 200, r.content
    res.refresh_from_db()
    assert res.total == Decimal("100.00") and pay.refundable_amount(res) == Decimal("100.00")


def test_a_change_cannot_take_someone_elses_room_or_cross_hotels():
    h, other = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    first, second = book(h, 0, 3, 5), book(h, 0, 6, 8)
    r = api(h["admin"]).post(change_url(first), {"check_out": str(D(7))}, format="json")
    assert r.status_code == 409, r.content
    assert api(h["admin"]).post(change_url(first), {"adults": 50}, format="json").status_code == 400
    assert api(h["admin"]).post(change_url(first), {}, format="json").status_code == 400
    assert api(h["admin"]).post(change_url(first), {"check_in": str(D(-1))}, format="json").status_code == 400
    assert api(other["admin"]).post(change_url(second), {"adults": 2}, format="json").status_code == 404
    assert api(h["cust"]).post(change_url(second), {"adults": 2}, format="json").status_code == 403
    Reservation.objects.filter(pk=first.pk).update(status="cancelled")
    assert api(h["admin"]).post(change_url(first), {"adults": 1}, format="json").status_code == 400


def test_reservations_can_be_searched_within_the_hotel():
    h, other = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    res = book(h, 0, 3, 5)

    def found(user, query):
        return [x["reference"] for x in api(user).get(f"/api/v1/reservations/?{query}").json()["results"]]
    assert found(h["admin"], "search=guest") == [res.reference]
    assert found(h["admin"], f"search={res.reference[3:7].lower()}") == [res.reference]
    assert found(h["admin"], "search=nobody") == []
    assert found(h["admin"], f"arriving_from={D(3)}&arriving_to={D(3)}") == [res.reference]
    assert found(h["admin"], f"arriving_from={D(4)}") == []
    assert found(other["admin"], "search=guest") == []
    assert api(h["admin"]).get("/api/v1/reservations/?arriving_from=soon").status_code == 400


def test_audit_log_is_readable_only_within_scope_and_never_writable():
    h, other = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    book(h, 0, 3, 5)
    rows = api(h["admin"]).get("/api/v1/audit-logs/?action=reservation.created").json()["results"]
    assert len(rows) == 1 and rows[0]["hotel"] == h["t"].name
    assert api(other["admin"]).get("/api/v1/audit-logs/?action=reservation.created").json()["results"] == []
    assert api(h["cust"]).get("/api/v1/audit-logs/").status_code == 403
    assert api(h["admin"]).post("/api/v1/audit-logs/", {}, format="json").status_code == 405
    assert api(h["admin"]).delete(f"/api/v1/audit-logs/{rows[0]['id']}/").status_code == 404
    assert api(h["admin"]).get("/api/v1/audit-logs/?from=2026-13-40").status_code == 400


def test_guest_sees_the_price_and_terms_and_must_accept_what_they_saw():
    h = ready()
    h["cust"].email_verified = True
    h["cust"].save()
    h["t"].settings = {**h["t"].settings, "tax_rate_percent": 10, "website": {"booking_policy": "No parties."},
                       "cancellation_policy": {"free_days": 2, "fee_percent": "50", "no_show_fee_percent": "100"}}
    h["t"].save()
    body = {"check_in": str(D(3)), "check_out": str(D(5)), "adults": 1, "items": [{"room": str(h["rooms"][0].pk)}]}
    base = "/api/v1/public/hotels/hotel-a/"
    q = api(h["cust"]).post(base + "quote/", body, format="json")
    assert q.status_code == 200, q.content
    quote = q.json()
    assert [n["rate"] for n in quote["rooms"][0]["nights"]] == ["100.00", "100.00"]
    assert (quote["tax"], quote["total"]) == ("20.00", "220.00")
    assert [x["title"] for x in quote["terms"]["sections"]] == ["Cancellation", "Booking policy"]
    assert Reservation.objects.count() == 0
    ok = {**body, "accept_terms": True, "terms_version": quote["terms"]["version"], "expected_total": quote["total"]}
    post = lambda data: api(h["cust"]).post(base + "bookings/", data, format="json")  # noqa: E731
    assert post({**ok, "accept_terms": False}).status_code == 400
    assert post({**ok, "terms_version": "old"}).status_code == 409
    assert post({**ok, "expected_total": "200.00"}).status_code == 409
    assert Reservation.objects.count() == 0
    r = post(ok)
    assert r.status_code == 201, r.content
    accepted = Reservation.objects.get().accepted_terms
    assert accepted["version"] == quote["terms"]["version"] and accepted["total"] == "220.00"
    assert accepted["sections"][1]["text"] == "No parties."
    assert api(h["admin"]).post(base + "quote/", body, format="json").status_code == 403
