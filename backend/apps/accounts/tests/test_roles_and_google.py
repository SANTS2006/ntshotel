"""Google is faked: `_signing_key` returns a local test key, so nothing is fetched from the internet."""
import time
from datetime import timedelta
from decimal import Decimal

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.cache import cache
from django.utils import timezone

from apps.accounts import google
from apps.accounts.models import Role, User
from apps.payments import services as pay
from apps.reservations import services as rs
from apps.reservations.models import Guest
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

from .test_core import api, make_hotel

pytestmark = pytest.mark.django_db
CLIENT = "test-client.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def _setup(settings, monkeypatch):
    cache.clear()
    settings.GOOGLE_CLIENT_ID = CLIENT
    monkeypatch.setattr(google, "_signing_key", lambda token: KEY.public_key())


def credential(email="new@gmail.com", key=KEY, **claims):
    now = int(time.time())
    return jwt.encode({"iss": "https://accounts.google.com", "aud": CLIENT, "sub": "sub-1", "email": email,
                       "email_verified": True, "name": "Nia", "iat": now, "exp": now + 600, **claims}, key,
                      algorithm="RS256")


def sign_in(token, slug="hotel-a", **extra):
    cache.clear()
    headers = {}
    if slug == "platform":  # the platform area is entered only through its secret address
        from datetime import timedelta
        from django.utils import timezone
        from apps.accounts import platform_access as pa
        from apps.accounts.models import PlatformAccessSecret
        raw = "Zz" * 16
        PlatformAccessSecret.objects.get_or_create(digest=pa._digest(raw), defaults={"expires_at": timezone.now() + timedelta(hours=1)})
        headers = {"HTTP_X_PLATFORM_ACCESS": raw}
    return api().post("/api/v1/auth/google/", {"credential": token, "tenant": slug, **extra}, format="json", **headers)


def test_google_creates_a_guest_only_with_terms_and_rejects_bad_tokens():
    tenant, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    assert sign_in(credential()).data["error"]["code"] == "terms_required"
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bad in (credential(key=other_key), credential(aud="someone-else"), credential(exp=int(time.time()) - 10),
                credential(iss="https://evil.test"), credential(email_verified=False), "not-a-token"):
        assert sign_in(bad, accept_terms=True).status_code == 401
    assert sign_in(credential("x@company.test"), accept_terms=True).data["error"]["code"] == "google_not_authoritative"
    ok = sign_in(credential(), accept_terms=True)
    assert ok.status_code == 200 and ok.data["access"], ok.data
    user = User.objects.get(tenant=tenant, email="new@gmail.com")
    assert user.is_customer and user.email_verified and not user.has_usable_password()
    assert sign_in(credential(sub="someone-new")).status_code == 403  # pinned to the first Google account


def test_google_does_not_keep_a_password_set_before_the_email_was_proven():
    tenant, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    User.objects.create_user("v@gmail.com", "Attacker-Chose-1!", tenant=tenant, is_customer=True, email_verified=False)
    assert sign_in(credential("v@gmail.com")).status_code == 200
    assert not User.objects.get(email="v@gmail.com").has_usable_password()


def test_staff_may_use_google_once_their_account_is_active():
    tenant, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    staff = User.objects.create_user("s@gmail.com", "Pw-Strong-123!", tenant=tenant, role=tenant.roles.get(code="cashier"))
    assert sign_in(credential("s@gmail.com")).status_code == 200
    User.objects.filter(pk=staff.pk).update(must_change_password=True)
    assert sign_in(credential("s@gmail.com")).status_code == 403


def test_custom_roles_cannot_escalate_and_are_isolated():
    tenant, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    made = api(admin).post("/api/v1/roles/", {"name": "Night desk", "permissions": ["rooms.view"]}, format="json")
    assert made.status_code == 201 and made.data["code"] == "custom-night-desk", made.data
    url = f"/api/v1/roles/{made.data['id']}/"
    assert api(admin).post("/api/v1/roles/", {"name": "x", "permissions": ["platform.all"]}, format="json").status_code == 400
    system = tenant.roles.get(code="cashier")
    assert api(admin).patch(f"/api/v1/roles/{system.pk}/", {"permissions": []}, format="json").status_code == 403

    limited = Role.objects.create(tenant=tenant, code="custom-roler", name="Roler", permissions=["roles.manage"])
    roler = User.objects.create_user("r@a.test", "Pw-Strong-123!", tenant=tenant, role=limited)
    assert api(roler).patch(url, {"permissions": ["rooms.view", "payments.refund"]}, format="json").status_code == 400
    assert api(roler).patch(f"/api/v1/roles/{limited.pk}/", {"name": "me"}, format="json").status_code == 403

    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).patch(url, {"name": "taken"}, format="json").status_code == 404
    User.objects.create_user("n@a.test", "Pw-Strong-123!", tenant=tenant, role=Role.objects.get(pk=made.data["id"]))
    assert api(admin).delete(url).status_code == 400
    cashier = User.objects.create_user("c@a.test", "Pw-Strong-123!", tenant=tenant, role=system)
    assert api(cashier).get("/api/v1/roles/").status_code == 403


def test_guests_list_only_their_own_receipts():
    tenant, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    main = Branch.objects.get(tenant=tenant, is_main=True)
    category = RoomCategory.objects.create(tenant=tenant, name="Std", base_price="100.00")
    room = Room.objects.create(tenant=tenant, branch=main, category=category, number="1", max_adults=2)
    users = [User.objects.create_user(f"g{n}@x.test", "Pw-Strong-123!", tenant=tenant, is_customer=True,
                                      email_verified=True) for n in (1, 2)]
    guest = Guest.objects.create(tenant=tenant, branch=main, full_name="G", user=users[0])
    res = rs.create_reservation(tenant=tenant, branch=main, guest=guest, items=[{"room": room}], adults=1,
                                check_in=timezone.localdate() + timedelta(days=3),
                                check_out=timezone.localdate() + timedelta(days=4), source="phone")
    pay.record_manual_payment(res, Decimal("50"), "bank_transfer", user=admin, external_reference="T")
    mine = api(users[0]).get("/api/v1/my/receipts/").data
    assert [r["amount"] for r in mine] == ["50.00"]
    assert api(users[1]).get("/api/v1/my/receipts/").data == []
    assert api(users[1]).get(f"/api/v1/my/receipts/{mine[0]['id']}/").status_code == 404


def test_platform_admins_can_use_google_but_it_never_creates_one():
    User.objects.create_user("admin@gmail.com", "Pw-Strong-123!", is_platform_admin=True, is_staff=True)
    assert sign_in(credential("stranger@gmail.com"), "platform", accept_terms=True).status_code == 403
    assert not User.objects.filter(email="stranger@gmail.com").exists()
    ok = sign_in(credential("admin@gmail.com"), "platform")
    assert ok.status_code == 200 and ok.data["access"], ok.data
    assert sign_in(credential("admin@gmail.com", sub="another"), "platform").status_code == 403
    # a hotel guest with the same address is not a platform admin
    tenant, _ = make_hotel("Hotel A", "hotel-a", "a@a.test")
    User.objects.create_user("guest@gmail.com", None, tenant=tenant, is_customer=True, email_verified=True)
    assert sign_in(credential("guest@gmail.com", sub="g"), "platform").status_code == 403
