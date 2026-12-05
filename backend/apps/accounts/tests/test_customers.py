from datetime import date, timedelta

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import EmailVerificationCode, User
from apps.accounts.tests.test_core import make_hotel
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db
PW = "Customer-Pass-123!"


@pytest.fixture(autouse=True)
def _c():
    cache.clear()


def register(c, slug="hotel-a", email="cust@x.test", **kw):
    return c.post(f"/api/v1/public/hotels/{slug}/register/",
                  {"email": email, "password": PW, "full_name": "Cus Tomer", "accept_terms": True, **kw}, format="json")


def test_register_verify_login_flow():
    t, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    c = APIClient()
    assert register(c).status_code == 202
    u = User.objects.get(tenant=t, email="cust@x.test")
    assert u.is_customer and not u.email_verified and u.terms_version and u.terms_accepted_at
    assert u.password.startswith("argon2")
    login = {"email": "cust@x.test", "password": PW, "tenant": "hotel-a"}
    assert c.post("/api/v1/auth/login/", login).status_code == 403            # unverified
    real = EmailVerificationCode.issue(u)                                     # a fresh, known code
    body = {"tenant": "hotel-a", "email": "cust@x.test"}
    assert c.post("/api/v1/auth/verify-email/", {**body, "code": "WRONG1"}).status_code == 400
    assert c.post("/api/v1/auth/verify-email/", {**body, "code": real.lower()}).status_code == 200
    assert c.post("/api/v1/auth/verify-email/", {**body, "code": real}).status_code == 400  # single use
    assert c.post("/api/v1/auth/login/", login).status_code == 200


def test_terms_required_and_weak_password_rejected():
    make_hotel("Hotel A", "hotel-a", "a@a.test")
    c = APIClient()
    assert register(c, accept_terms=False).status_code == 400
    r = c.post("/api/v1/public/hotels/hotel-a/register/",
               {"email": "z@x.test", "password": "123", "full_name": "Z", "accept_terms": True}, format="json")
    assert r.status_code == 400
    assert not User.objects.filter(email="z@x.test").exists()


def test_duplicate_registration_does_not_reveal_existence():
    make_hotel("Hotel A", "hotel-a", "a@a.test")
    c = APIClient()
    r1, r2 = register(c), register(c)
    assert r1.status_code == r2.status_code == 202 and r1.data == r2.data
    assert User.objects.filter(email="cust@x.test").count() == 1


def test_code_attempt_limit_and_expiry():
    t, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    u = User.objects.create_user("c@x.test", PW, tenant=t, is_customer=True)
    code = EmailVerificationCode.issue(u)
    for _ in range(EmailVerificationCode.MAX_ATTEMPTS):
        assert EmailVerificationCode.verify(u, "AAAAAA") is False
    assert EmailVerificationCode.verify(u, code) is False  # locked out even with the right code
    code2 = EmailVerificationCode.issue(u)
    from django.utils import timezone
    EmailVerificationCode.objects.filter(user=u, used_at__isnull=True).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert EmailVerificationCode.verify(u, code2) is False


def test_resend_cooldown():
    make_hotel("Hotel A", "hotel-a", "a@a.test")
    c = APIClient()
    register(c)
    body = {"tenant": "hotel-a", "email": "cust@x.test"}
    assert c.post("/api/v1/auth/resend-code/", body).status_code == 202
    assert c.post("/api/v1/auth/resend-code/", body).status_code == 429


def test_online_booking_and_my_bookings_isolation():
    t, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    tb, _ = make_hotel("Hotel B", "hotel-b", "b@b.test")
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="S", base_price=50)
    room = Room.objects.create(tenant=t, branch=main, category=cat, number="1")
    mk = lambda e, tenant, **kw: User.objects.create_user(e, PW, tenant=tenant, is_customer=True, **kw)  # noqa: E731
    u1 = mk("u1@x.test", t, email_verified=True, full_name="U One")
    u2 = mk("u2@x.test", t, email_verified=True, full_name="U Two")
    unverified = mk("u3@x.test", t, email_verified=False)
    other_hotel = mk("u1@x.test", tb, email_verified=True)
    body = {"items": [{"room": str(room.id)}], "adults": 1,
            "check_in": (date.today() + timedelta(days=2)).isoformat(),
            "check_out": (date.today() + timedelta(days=3)).isoformat()}

    def as_(u):
        c = APIClient()
        c.force_authenticate(u)
        return c
    from apps.reservations.terms import booking_terms
    from apps.tenants.models import Tenant
    body |= {"accept_terms": True, "expected_total": "50.00",
             "terms_version": booking_terms(Tenant.objects.get(slug="hotel-a"))["version"]}
    url = "/api/v1/public/hotels/hotel-a/bookings/"
    assert APIClient().post(url, body, format="json").status_code == 401
    assert as_(unverified).post(url, body, format="json").status_code == 403
    assert as_(other_hotel).post(url, body, format="json").status_code == 403
    r = as_(u1).post(url, {**body, "status": "confirmed", "total": "1"}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["status"] == "awaiting_payment" and r.data["source"] == "online" and r.data["total"] == "50.00"
    assert as_(u2).post(url, body, format="json").status_code == 409          # held by u1
    assert [b["reference"] for b in as_(u1).get("/api/v1/my/bookings/").data] == [r.data["reference"]]
    assert as_(u2).get("/api/v1/my/bookings/").data == []
    assert as_(u2).get(f"/api/v1/reservations/{r.data['id']}/").status_code == 403  # no staff permissions
    assert as_(u2).get("/api/v1/rooms/").status_code == 403
