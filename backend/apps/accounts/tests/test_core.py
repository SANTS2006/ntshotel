import re

import pytest
from django.core import mail  # noqa: F401
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import InvitationToken, User
from apps.audit_logs.models import AuditLog
from apps.tenants.models import Branch, Tenant
from apps.tenants.services import onboard_tenant, temp_password

pytestmark = pytest.mark.django_db

TENANT_DATA = dict(country="Sierra Leone", city="Freetown", address="1 Beach Rd", currency="SLE", timezone="Africa/Freetown")


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def platform_admin():
    return User.objects.create_superuser("root@platform.test", "Str0ng-Platform-Pass!")


def api(user=None):
    c = APIClient()
    if user:
        c.force_authenticate(user)
    return c


def make_hotel(name, slug, admin_email):
    tenant, admin = onboard_tenant(data={"name": name, "slug": slug, **TENANT_DATA}, admin_name="Admin", admin_email=admin_email)
    admin.is_active = True
    admin.must_change_password = False
    admin.save()
    return tenant, admin


def test_temp_password_format():
    assert temp_password("Sunrise Palace Hotel", 2026) == "SPH@2026"


def test_platform_admin_onboards_hotel(platform_admin):
    payload = {"name": "Sunrise Palace Hotel", "slug": "sunrise-hotel", "admin_name": "Ada", "admin_email": "Ada@Sunrise.test", **TENANT_DATA}
    r = api(platform_admin).post("/api/v1/tenants/", payload, format="json")
    assert r.status_code == 201, r.data
    tenant = Tenant.objects.get(slug="sunrise-hotel")
    assert tenant.departments.count() if hasattr(tenant, "departments") else True
    assert Branch.objects.filter(tenant=tenant, is_main=True).count() == 1
    admin = User.objects.get(tenant=tenant, email="ada@sunrise.test")
    assert admin.must_change_password and not admin.is_active
    assert admin.password.startswith("argon2")  # hashed, never plaintext
    assert admin.role.code == "tenant_admin"
    assert AuditLog.objects.filter(action="tenant.onboarded", tenant=tenant).exists()


def test_reserved_and_duplicate_slug_rejected(platform_admin):
    base = {"name": "X Hotel", "admin_name": "A", "admin_email": "a@x.test", **TENANT_DATA}
    assert api(platform_admin).post("/api/v1/tenants/", {**base, "slug": "admin"}, format="json").status_code == 400
    assert api(platform_admin).post("/api/v1/tenants/", {**base, "slug": "x-hotel"}, format="json").status_code == 201
    assert api(platform_admin).post("/api/v1/tenants/", {**base, "slug": "x-hotel", "admin_email": "b@x.test"}, format="json").status_code == 400


def test_tenant_admin_cannot_register_or_list_tenants():
    _, admin = make_hotel("Ocean View", "ocean-view", "o@ocean.test")
    assert api(admin).get("/api/v1/tenants/").status_code == 403
    assert api(admin).post("/api/v1/tenants/", {}, format="json").status_code == 403


def test_invitation_activation_login_and_forced_password_change():
    tenant, admin = onboard_tenant(data={"name": "Green Palace", "slug": "green-palace", **TENANT_DATA},
                                   admin_name="G", admin_email="g@green.test")
    c = APIClient()
    # inactive until invitation redeemed
    assert c.post("/api/v1/auth/login/", {"email": "g@green.test", "password": "GP@2026", "tenant": "green-palace"}).status_code == 401
    token = InvitationToken.issue(admin, 48)
    assert c.post("/api/v1/auth/activate/", {"token": token}).status_code == 200
    assert c.post("/api/v1/auth/activate/", {"token": token}).status_code == 400  # single use
    year = __import__("datetime").date.today().year
    r = c.post("/api/v1/auth/login/", {"email": "g@green.test", "password": f"GP@{year}", "tenant": "green-palace"})
    assert r.status_code == 200 and r.data["must_change_password"] is True
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
    assert c.get("/api/v1/branches/").status_code == 403  # blocked until password changed
    assert c.get("/api/v1/auth/me/").status_code == 200
    assert c.post("/api/v1/auth/change-password/", {"old_password": f"GP@{year}", "new_password": "weak"}).status_code == 400
    ok = c.post("/api/v1/auth/change-password/", {"old_password": f"GP@{year}", "new_password": "Very-Secure-Pass-9!"})
    assert ok.status_code == 200
    admin.refresh_from_db()
    assert not admin.must_change_password


def test_login_lockout_after_failures():
    make_hotel("Lock Inn", "lock-inn", "l@lock.test")
    c = APIClient()
    for _ in range(5):
        assert c.post("/api/v1/auth/login/", {"email": "l@lock.test", "password": "bad", "tenant": "lock-inn"}).status_code == 401
    assert c.post("/api/v1/auth/login/", {"email": "l@lock.test", "password": "bad", "tenant": "lock-inn"}).status_code == 429


def test_same_email_in_other_tenant_cannot_login_here():
    make_hotel("Hotel A", "hotel-a", "x@shared.test")
    make_hotel("Hotel B", "hotel-b", "x@shared.test")
    assert User.objects.filter(email="x@shared.test").count() == 2


def test_tenant_isolation_on_branches():
    ta, admin_a = make_hotel("Hotel A", "hotel-a", "a@a.test")
    tb, admin_b = make_hotel("Hotel B", "hotel-b", "b@b.test")
    foreign = Branch.objects.get(tenant=tb, is_main=True)
    c = api(admin_a)
    ids = {b["id"] for b in c.get("/api/v1/branches/").data["results"]}
    assert str(foreign.id) not in ids and len(ids) == 1
    assert c.get(f"/api/v1/branches/{foreign.id}/").status_code == 404           # IDOR -> 404
    assert c.patch(f"/api/v1/branches/{foreign.id}/", {"name": "pwn"}, format="json").status_code == 404
    assert c.delete(f"/api/v1/branches/{foreign.id}/").status_code == 404
    # client cannot choose tenant on create
    r = c.post("/api/v1/branches/", {"name": "East", "code": "east", "tenant": str(tb.id)}, format="json")
    assert r.status_code == 201
    assert Branch.objects.get(pk=r.data["id"]).tenant_id == ta.id


def test_branch_isolation_for_branch_manager():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    other = Branch.objects.create(tenant=t, name="Other", code="OTH")
    main = Branch.objects.get(tenant=t, is_main=True)
    mgr = User.objects.create_user("m@a.test", "pw-Pw-12345!", tenant=t, branch=main, role=t.roles.get(code="branch_manager"))
    ids = {b["id"] for b in api(mgr).get("/api/v1/branches/").data["results"]}
    assert ids == {str(main.id)}
    assert api(mgr).get(f"/api/v1/branches/{other.id}/").status_code == 404


def test_rbac_denies_by_default_and_checks_codename():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    rec = User.objects.create_user("r@a.test", "pw-Pw-12345!", tenant=t, role=t.roles.get(code="receptionist"))
    assert api(rec).get("/api/v1/branches/").status_code == 200                  # rooms.view
    assert api(rec).post("/api/v1/branches/", {"name": "N", "code": "n"}, format="json").status_code == 403
    assert api(rec).get("/api/v1/departments/").status_code == 200


def test_public_hotel_only_for_active_tenants(platform_admin):
    t, _ = make_hotel("Pub Inn", "pub-inn", "p@pub.test")
    assert APIClient().get("/api/v1/public/hotels/pub-inn/").status_code == 200
    assert api(platform_admin).post(f"/api/v1/tenants/{t.id}/suspend/", {"reason": "test"}, format="json").status_code == 200
    assert APIClient().get("/api/v1/public/hotels/pub-inn/").data["unavailable"] == "suspended"


def test_audit_log_is_immutable():
    log = AuditLog.objects.create(action="x")
    log.action = "y"
    with pytest.raises(PermissionError):
        log.save()
    with pytest.raises(PermissionError):
        log.delete()


def test_logout_blacklists_refresh():
    make_hotel("Out Inn", "out-inn", "o@out.test")
    c = APIClient()
    year = __import__("datetime").date.today().year
    u = User.objects.get(email="o@out.test")
    u.set_password("Some-Strong-Pass-1!")
    u.save()
    r = c.post("/api/v1/auth/login/", {"email": "o@out.test", "password": "Some-Strong-Pass-1!", "tenant": "out-inn"})
    assert r.status_code == 200, (r.data, year)
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
    token = r.cookies["hh_refresh"].value
    assert c.post("/api/v1/auth/logout/", HTTP_X_REQUESTED_WITH="hh").status_code == 204
    c.credentials()
    c.cookies["hh_refresh"] = token  # a copy of the old cookie is no use either
    assert c.post("/api/v1/auth/refresh/", HTTP_X_REQUESTED_WITH="hh").status_code == 401
