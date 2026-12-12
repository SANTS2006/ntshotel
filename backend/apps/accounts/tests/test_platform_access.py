import re
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts import platform_access as pa
from apps.accounts.models import PlatformAccessSecret, User
from apps.tenants.tests.test_messages import two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db
OURS = {"HTTP_X_REQUESTED_WITH": "hh"}
PASSWORD = "Correct-horse-9!"


@pytest.fixture(autouse=True)
def clean():
    from rest_framework.settings import api_settings
    from rest_framework.throttling import ScopedRateThrottle
    cache.clear()
    ScopedRateThrottle.THROTTLE_RATES = {**api_settings.DEFAULT_THROTTLE_RATES, "platform_access": "1000/hour"}  # only the limit test tightens it
    yield
    ScopedRateThrottle.THROTTLE_RATES = api_settings.DEFAULT_THROTTLE_RATES


def secret(client=None):
    r = (client or APIClient()).post("/api/v1/auth/platform-access/", **OURS)
    assert r.status_code == 200
    return r.data["code"]


def head(code):
    return {"HTTP_X_PLATFORM_ACCESS": code}


@pytest.fixture
def admin(two_hotels):
    a = two_hotels[4]
    a.set_password(PASSWORD)
    a.save()
    return a


def login(email, code=None):
    return APIClient().post("/api/v1/auth/login/", {"email": email, "password": PASSWORD, "tenant": "platform"}, format="json", **OURS, **(head(code) if code else {}))


def test_secret_is_32_letters_and_digits_random_unique_and_never_stored_plain():
    codes = {secret() for _ in range(25)}
    assert len(codes) == 25
    assert all(re.fullmatch(r"[A-Za-z0-9]{32}", c) for c in codes)
    assert PlatformAccessSecret.objects.count() == 25
    stored = " ".join(PlatformAccessSecret.objects.values_list("digest", flat=True))
    assert not any(c in stored for c in codes) and all(len(d) == 64 for d in PlatformAccessSecret.objects.values_list("digest", flat=True))


def test_asking_needs_our_page_and_is_rate_limited():
    assert APIClient().post("/api/v1/auth/platform-access/").status_code == 404  # not from our page
    from rest_framework.throttling import ScopedRateThrottle
    ScopedRateThrottle.THROTTLE_RATES = {**ScopedRateThrottle.THROTTLE_RATES, "platform_access": "3/hour"}
    c = APIClient()
    codes = [c.post("/api/v1/auth/platform-access/", **OURS).status_code for _ in range(5)]
    assert codes[:2] == [200, 200] and 429 in codes[2:]  # the refused request above counted as the first


def test_signing_in_needs_the_secret_and_still_needs_the_password(admin):
    code = secret()
    assert login(admin.email).status_code == 401  # no secret: same answer as a wrong password
    assert login(admin.email, "A" * 32).status_code == 401  # a guess
    bad = APIClient().post("/api/v1/auth/login/", {"email": admin.email, "password": "wrong", "tenant": "platform"}, format="json", **OURS, **head(code))
    assert bad.status_code == 401  # the secret is not proof of identity
    ok = login(admin.email, code)
    assert ok.status_code == 200 and PlatformAccessSecret.objects.get().claimed_by_id == admin.pk


def test_every_platform_endpoint_needs_the_live_secret_and_tenant_admins_never_get_in(admin, two_hotels):
    palm, owner = two_hotels[0], two_hotels[1]
    code = secret()
    token = login(admin.email, code).data["access"]
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    for path in ("/api/v1/platform/plans/", "/api/v1/tenants/", "/api/v1/platform/records/modules/", "/api/v1/auth/me/", "/api/v1/rooms/"):
        assert c.get(path).status_code == 404, path  # valid token, no secret
        assert c.get(path, **head("B" * 32)).status_code == 404, path  # wrong secret
        assert c.get(path, **head(code)).status_code != 404, path
    # a hotel administrator gains nothing from knowing the address
    owner.set_password(PASSWORD)
    owner.save()
    t = APIClient().post("/api/v1/auth/login/", {"email": owner.email, "password": PASSWORD, "tenant": palm.slug}, format="json", **OURS, **head(code)).data["access"]
    h = APIClient()
    h.credentials(HTTP_AUTHORIZATION=f"Bearer {t}", **head(code))
    assert h.get("/api/v1/platform/plans/").status_code == 403


def test_expired_and_revoked_secrets_are_refused(admin):
    code = secret()
    token = login(admin.email, code).data["access"]
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", **head(code))
    assert c.get("/api/v1/platform/plans/").status_code == 200
    PlatformAccessSecret.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert c.get("/api/v1/platform/plans/").status_code == 404 and APIClient().get("/api/v1/auth/platform-access/check/", **head(code)).status_code == 404
    PlatformAccessSecret.objects.update(expires_at=timezone.now() + timedelta(hours=1), revoked_at=timezone.now())
    assert c.get("/api/v1/platform/plans/").status_code == 404


def test_logout_kills_the_old_address_and_a_new_one_works(admin):
    code = secret()
    session = APIClient()
    login_response = session.post("/api/v1/auth/login/", {"email": admin.email, "password": PASSWORD, "tenant": "platform"}, format="json", **OURS, **head(code))
    session.credentials(HTTP_AUTHORIZATION=f"Bearer {login_response.data['access']}", **head(code))
    assert session.get("/api/v1/platform/plans/").status_code == 200
    assert session.post("/api/v1/auth/logout/", **OURS, **head(code)).status_code == 204
    assert session.get("/api/v1/platform/plans/").status_code == 404  # the address is dead
    assert APIClient().get("/api/v1/auth/platform-access/check/", **head(code)).status_code == 404
    assert session.post("/api/v1/auth/refresh/", **OURS, **head(code)).status_code == 401  # and so is the session
    assert login(admin.email, code).status_code == 401  # it cannot be used to sign in again
    fresh = secret()
    assert fresh != code and login(admin.email, fresh).status_code == 200


def test_the_check_answers_204_or_a_bare_404(admin):
    code = secret()
    assert APIClient().get("/api/v1/auth/platform-access/check/", **head(code)).status_code == 204
    r = APIClient().get("/api/v1/auth/platform-access/check/", **head("short"))
    assert r.status_code == 404 and not r.content


def test_a_clash_between_simultaneous_requests_is_redrawn_not_shared(monkeypatch):
    """Two requests that drew the same text at the same moment: the unique hash lets only one keep it, the other draws again."""
    from apps.accounts import platform_access
    first = secret()
    draws = iter(first + "x" * 64)  # the next request draws the very same 32 characters, then fresh ones
    real = platform_access.secrets.choice
    monkeypatch.setattr(platform_access.secrets, "choice", lambda alphabet: next(draws, None) or real(alphabet))
    second = APIClient().post("/api/v1/auth/platform-access/", **OURS).data["code"]
    assert second != first and PlatformAccessSecret.objects.count() == 2
