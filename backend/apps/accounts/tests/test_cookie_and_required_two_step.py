import time
from datetime import timedelta

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts import mfa
from apps.accounts.models import Role

from .test_security import OLD, bearer, hotel, outbox, refresh, sign_in, token_of  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db


def test_the_refresh_token_is_only_ever_in_a_locked_down_cookie(hotel, settings):
    settings.AUTH_COOKIE_SECURE = True
    r = sign_in()
    assert "refresh" not in r.data
    cookie = r.cookies["hh_refresh"]
    assert cookie["httponly"] and cookie["secure"] and cookie["samesite"] == "Strict" and cookie["path"] == "/api/v1/auth/"
    assert refresh(token_of(r), header=False).status_code == 401  # a bare cross-site form cannot use the cookie
    assert APIClient().post("/api/v1/auth/refresh/", {"refresh": token_of(r)}, HTTP_X_REQUESTED_WITH="hh").status_code == 401
    rotated = refresh(token_of(r))
    assert rotated.status_code == 200 and "refresh" not in rotated.data and token_of(rotated) != token_of(r)
    assert refresh(token_of(rotated)).status_code == 200  # the replacement has now been used...
    assert refresh(token_of(r)).status_code == 401  # ...so the old one is dead


def test_a_lost_reply_does_not_sign_the_person_out_but_only_once(hotel):
    first = sign_in()
    lost = refresh(token_of(first))  # the browser never receives this
    again = refresh(token_of(first))
    assert again.status_code == 200 and token_of(again) != token_of(lost)
    assert refresh(token_of(first)).status_code == 401
    assert refresh(token_of(lost)).status_code == 401
    assert refresh(token_of(again)).status_code == 200


def test_the_grace_never_outlives_sign_out_or_can_be_switched_off(hotel, settings):
    first = sign_in()
    rotated = refresh(token_of(first))
    assert bearer(rotated.data["access"]).post("/api/v1/auth/logout-all/").status_code == 200
    assert refresh(token_of(first)).status_code == 401
    settings.REFRESH_REUSE_SECONDS = 0
    other = sign_in()
    refresh(token_of(other))
    assert refresh(token_of(other)).status_code == 401


def test_an_expired_foreign_or_garbled_cookie_is_refused_not_an_error(hotel):
    header, payload, signature = token_of(sign_in()).split(".")
    expired = RefreshToken.for_user(hotel[1])
    expired.set_exp(lifetime=timedelta(seconds=-60))
    for token in (f"{header}.{payload}.{signature[::-1]}", str(expired), "not-a-token"):
        assert refresh(token).status_code == 401


def test_a_role_can_require_two_step(hotel):
    tenant, owner = hotel
    access = sign_in().data["access"]
    role = Role.objects.get(tenant=tenant, pk=owner.role_id)
    url = f"/api/v1/roles/{role.pk}/two-step/"
    assert bearer(access).post(url, {"required": True}, format="json").data["require_two_step"] is True

    me = bearer(access).get("/api/v1/auth/me/")
    assert me.status_code == 200 and me.data["two_step_required"] and not me.data["mfa_enabled"]
    blocked = bearer(access).get("/api/v1/roles/")
    assert blocked.status_code == 403 and "two-step" in str(blocked.data)

    secret = bearer(access).post("/api/v1/auth/mfa/setup/", {"password": OLD}, format="json").data["secret"]
    done = bearer(access).post("/api/v1/auth/mfa/enable/", {"code": mfa.code_at(secret, int(time.time() // 30))}, format="json")
    assert done.status_code == 200, done.data
    assert bearer(access).get("/api/v1/roles/").status_code == 200
    off = bearer(access).post("/api/v1/auth/mfa/disable/", {"password": OLD, "code": done.data["recovery_codes"][0]},
                              format="json")
    assert off.status_code == 403


def test_only_this_hotels_role_managers_can_set_the_rule(hotel):
    from .test_core import make_hotel
    tenant, owner = hotel
    _, other = make_hotel("Reef", "reef", "o@reef.test")
    client = APIClient()
    client.force_authenticate(other)
    assert client.post(f"/api/v1/roles/{owner.role_id}/two-step/", {"required": True}, format="json").status_code == 404
