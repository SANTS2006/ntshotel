"""Guests can get their data and have it removed; money records stay; no hotel reaches another's guests."""
import json
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.audit_logs.models import AuditLog
from apps.cashiering.testing import open_till
from apps.guestcare import privacy
from apps.guestcare.models import ErasureRequest, Notification
from apps.payments import services as pay
from apps.payments.models import Payment, Receipt
from apps.reports.tests.test_phase10 import D, _c, api, book, hotel  # noqa: F401  (fixtures)
from apps.reservations import services as rs
from apps.reservations.models import Guest, Reservation

pytestmark = pytest.mark.django_db


def ready(*args):
    h = hotel(*args)
    g = h["guest"]
    g.full_name, g.email, g.phone, g.id_number = "Fatu Bangura", "fatu@x.test", "+23276000000", "SL123"
    g.save()
    return h


def past_stay(h):
    """A finished, paid stay: checked out in the books without walking through the front desk."""
    open_till(h["admin"])
    res = book(h, 0, 0, 1, special_requests="Ground floor, bad knee")
    pay.record_manual_payment(res, res.total, "cash", user=h["admin"])
    Reservation.objects.filter(pk=res.pk).update(status="checked_out", check_in=D(-3), check_out=D(-2))
    res.refresh_from_db()
    return res


def test_customer_downloads_only_their_own_data():
    a, b = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    past_stay(a)
    r = api(a["cust"]).get("/api/v1/my/data/")
    assert r.status_code == 200 and "attachment" in r["Content-Disposition"]
    data = json.loads(r.content)
    assert data["account"]["email"] == a["cust"].email and len(data["bookings"]) == 1 and len(data["payments"]) == 1
    assert data["guest_records"][0]["id_number"] == "SL123"
    assert json.loads(api(b["cust"]).get("/api/v1/my/data/").content)["bookings"] == []
    assert api(a["admin"]).get("/api/v1/my/data/").status_code == 403
    assert api(b["admin"]).get(f"/api/v1/guests/{a['guest'].pk}/data/").status_code == 404
    assert api(a["admin"]).get(f"/api/v1/guests/{a['guest'].pk}/data/").status_code == 200


def test_erasure_strips_the_person_and_keeps_the_money_records(django_capture_on_commit_callbacks, monkeypatch):
    sent = []
    monkeypatch.setattr(privacy, "send_email", lambda to, *a, **k: sent.append(to))
    h = ready()
    res = past_stay(h)
    cust, email = h["cust"], h["cust"].email
    assert api(cust).post("/api/v1/my/data/erasure/", {"reason": "moving"}, format="json").status_code == 201
    assert api(cust).post("/api/v1/my/data/erasure/", {}, format="json").status_code == 200  # still just one
    row = api(h["admin"]).get("/api/v1/erasure-requests/").json()["results"][0]
    assert row["blockers"] == []
    with django_capture_on_commit_callbacks(execute=True):
        r = api(h["admin"]).post(f"/api/v1/erasure-requests/{row['id']}/approve/", {}, format="json")
    assert r.status_code == 200, r.content
    guest = Guest.objects.get(pk=h["guest"].pk)
    assert (guest.full_name, guest.email, guest.phone, guest.id_number, guest.user) == ("Removed guest", "", "", "", None)
    user = User.objects.get(pk=cust.pk)
    assert not user.is_active and email not in (user.email, user.username) and not user.has_usable_password()
    res.refresh_from_db()
    assert res.special_requests == "" and Payment.objects.count() == 1 and Receipt.objects.count() == 1
    assert not Notification.objects.filter(user=user).exists()
    assert sent == ["fatu@x.test"]
    assert "Fatu" not in json.dumps(list(AuditLog.objects.values("previous_values", "new_values")), default=str)
    assert api(h["admin"]).get("/api/v1/guests/").json()["results"] == []
    with pytest.raises(rs.BookingError):
        rs.create_reservation(tenant=h["t"], branch=h["main"], guest=guest, items=[{"room": h["rooms"][1]}],
                              check_in=D(5), check_out=D(6), adults=1, source="walk_in")
    again = api(h["admin"]).post(f"/api/v1/erasure-requests/{row['id']}/approve/", {}, format="json")
    assert again.status_code == 400


def test_erasure_waits_for_open_bookings_and_a_refusal_needs_a_reason():
    h = ready()
    book(h, 0, 2, 4)
    made, _ = privacy.open_request(h["guest"], user=h["admin"])
    url = f"/api/v1/erasure-requests/{made.pk}/"
    assert api(h["admin"]).post(url + "approve/", {}, format="json").status_code == 400
    assert Guest.objects.get(pk=h["guest"].pk).full_name == "Fatu Bangura"
    assert api(h["admin"]).post(url + "refuse/", {}, format="json").status_code == 400
    assert api(h["admin"]).post(url + "refuse/", {"note": "You still have a booking."}, format="json").status_code == 200
    assert ErasureRequest.objects.get(pk=made.pk).status == "refused"


def test_only_this_hotels_managers_handle_requests():
    a, b = ready(), ready("Hotel B", "hotel-b", "b@b.test")
    made, _ = privacy.open_request(a["guest"], user=a["admin"])
    assert api(b["admin"]).get("/api/v1/erasure-requests/").json()["results"] == []
    assert api(b["admin"]).post(f"/api/v1/erasure-requests/{made.pk}/approve/", {}, format="json").status_code == 404
    r = api(b["admin"]).post("/api/v1/erasure-requests/", {"guest": str(a["guest"].pk)}, format="json")
    assert r.status_code == 400
    assert api(a["cust"]).get("/api/v1/erasure-requests/").status_code == 403


def test_retention_removes_only_guests_quiet_for_long_enough():
    h = ready()
    past_stay(h)
    walk_in = Guest.objects.create(tenant=h["t"], branch=h["main"], full_name="Old Visitor")
    fresh = Guest.objects.create(tenant=h["t"], branch=h["main"], full_name="New Visitor")
    long_ago = timezone.now() - timedelta(days=800)
    Guest.objects.exclude(pk=fresh.pk).update(created_at=long_ago)
    assert privacy.apply_retention() == 0  # not switched on
    h["t"].settings = {**h["t"].settings, "guest_data_retention_months": 12}
    h["t"].save()
    preview = api(h["admin"]).get("/api/v1/privacy/retention-preview/").json()
    assert preview == {"months": 12, "guests": 1}  # the other stayed days ago
    assert privacy.apply_retention() == 1
    assert Guest.objects.get(pk=walk_in.pk).full_name == "Removed guest"
    assert Guest.objects.get(pk=fresh.pk).full_name == "New Visitor"
    r = api(h["admin"]).patch("/api/v1/hotel/settings/", {"guest_data_retention_months": 2}, format="json")
    assert r.status_code == 400
