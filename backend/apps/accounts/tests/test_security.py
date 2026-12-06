import io
import re
import time

import pytest
from django.core.cache import cache
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounts import mfa, security
from apps.accounts.models import PasswordResetToken, Role, User

from .test_core import api, make_hotel

pytestmark = pytest.mark.django_db

OLD, NEW = "Old-Strong-Passw0rd!", "New-Strong-Passw0rd!"


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(security, "send_email", lambda to, subject, html, sender_name=None, **kw: sent.append((to, subject, html)))
    return sent


@pytest.fixture
def hotel():
    tenant, owner = make_hotel("Palm", "palm", "owner@palm.test")
    owner.set_password(OLD)
    owner.save()
    return tenant, owner


def sign_in(password=OLD, email="owner@palm.test", tenant="palm", **extra):
    return APIClient().post("/api/v1/auth/login/", {"email": email, "password": password, "tenant": tenant, **extra},
                            format="json")


def bearer(access):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return c


def ask(email="owner@palm.test", tenant="palm"):
    return APIClient().post("/api/v1/auth/password-reset/", {"email": email, "tenant": tenant}, format="json")


def confirm(token, password=NEW):
    return APIClient().post("/api/v1/auth/password-reset/confirm/", {"token": token, "new_password": password}, format="json")


def token_of(response):
    return response.cookies["hh_refresh"].value


def refresh(token, header=True):
    client = APIClient()
    client.cookies["hh_refresh"] = token
    return client.post("/api/v1/auth/refresh/", **({"HTTP_X_REQUESTED_WITH": "hh"} if header else {}))


def emailed_token(outbox):
    return re.search(r"reset-password\?token=([\w-]+)", outbox[-1][2]).group(1)


# ------------------------------------------------------------------ password reset
def test_reset_changes_the_password_once_and_ends_sessions(hotel, outbox):
    session_response = sign_in()
    session = session_response.data
    assert ask().status_code == 202
    token = emailed_token(outbox)
    assert token not in str(PasswordResetToken.objects.values_list("token_hash", flat=True))

    assert confirm(token, "short").status_code == 400  # a weak password does not use the link up
    assert confirm(token).status_code == 200
    assert confirm(token, "Another-Strong-Passw0rd!").status_code == 400
    assert sign_in(OLD).status_code == 401
    assert sign_in(NEW).status_code == 200
    assert bearer(session["access"]).get("/api/v1/auth/me/").status_code == 401
    assert refresh(token_of(session_response)).status_code == 401
    assert "reset" in outbox[-1][1]


def test_reset_answers_the_same_and_sends_nothing_for_unknown_or_closed_accounts(hotel, outbox):
    tenant, owner = hotel
    answers = [ask("nobody@palm.test"), ask(tenant="no-such-hotel"), ask(tenant="platform")]  # not a platform admin
    owner.is_active = False
    owner.save()
    cache.clear()
    answers.append(ask())
    assert {(r.status_code, r.data["detail"]) for r in answers} == {(202, answers[0].data["detail"])}
    assert outbox == []


def test_reset_stays_inside_one_hotel_and_only_the_newest_link_works(hotel, outbox):
    make_hotel("Reef", "reef", "owner@palm.test")  # same email at another hotel
    ask()
    first = emailed_token(outbox)
    ask()  # within the cooldown: nothing new
    assert len(outbox) == 1
    cache.clear()
    ask()
    assert confirm(first).status_code == 400
    assert confirm(emailed_token(outbox)).status_code == 200
    assert not User.objects.get(tenant__slug="reef").check_password(NEW)


def test_an_expired_invitation_cannot_be_revived_by_a_reset(hotel, outbox):
    _, owner = hotel
    owner.must_change_password, owner.temp_password_expires_at = True, "2000-01-01T00:00:00Z"
    owner.save()
    ask()
    assert outbox == []


def test_changing_the_password_ends_other_sessions(hotel, outbox):
    first, second_response = sign_in().data, sign_in()
    second = second_response.data
    r = bearer(first["access"]).post("/api/v1/auth/change-password/", {"old_password": OLD, "new_password": NEW}, format="json")
    assert r.status_code == 200
    assert bearer(second["access"]).get("/api/v1/auth/me/").status_code == 401
    assert refresh(token_of(second_response)).status_code == 401


def test_sign_out_everywhere(hotel):
    first_response, second_response = sign_in(), sign_in()
    first = first_response.data
    rotated = refresh(token_of(second_response))
    assert rotated.status_code == 200
    assert bearer(first["access"]).post("/api/v1/auth/logout-all/").status_code == 200
    for token in (token_of(first_response), token_of(rotated)):
        assert refresh(token).status_code == 401


# ------------------------------------------------------------------ profile
def test_profile_changes_only_name_and_phone(hotel):
    _, owner = hotel
    r = api(owner).patch("/api/v1/auth/me/", {"full_name": "Ada", "phone": "+232 76 111222", "email": "x@y.test",
                                              "is_platform_admin": True}, format="json")
    assert r.status_code == 200, r.data
    owner.refresh_from_db()
    assert (owner.full_name, owner.phone, owner.email, owner.is_platform_admin) == ("Ada", "+232 76 111222", "owner@palm.test", False)
    assert api(owner).patch("/api/v1/auth/me/", {"full_name": ""}, format="json").status_code == 400


# ------------------------------------------------------------------ two-step sign-in
def test_totp_matches_the_rfc_6238_vector():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"
    assert mfa.code_at(secret, 59 // 30) == "287082"
    assert mfa.matching_step(secret, "287082", now=59) == 1
    assert mfa.matching_step(secret, "287082", last_step=1, now=59) is None  # not twice


def now_code(secret, offset=0):
    return mfa.code_at(secret, int(time.time()) // mfa.STEP + offset)


def turn_on(user):
    client = api(user)
    assert client.post("/api/v1/auth/mfa/setup/", {"password": "wrong"}, format="json").status_code == 400
    setup = client.post("/api/v1/auth/mfa/setup/", {"password": OLD}, format="json").data
    assert setup["qr_svg"].lstrip().startswith("<?xml") and setup["secret"] in setup["uri"]
    user.refresh_from_db()
    assert setup["secret"] not in user.mfa_secret  # stored encrypted
    assert client.post("/api/v1/auth/mfa/enable/", {"code": "000000x"}, format="json").status_code == 400
    r = client.post("/api/v1/auth/mfa/enable/", {"code": now_code(setup["secret"], -1)}, format="json")
    assert r.status_code == 200, r.data
    user.refresh_from_db()
    return setup["secret"], r.data["recovery_codes"]


def test_two_step_sign_in(hotel, outbox):
    _, owner = hotel
    secret, recovery = turn_on(owner)
    assert sign_in().data["error"]["code"] == "mfa_required"
    assert sign_in("wrong-password", otp=now_code(secret)).data["error"]["code"] == "authentication_failed"
    assert sign_in(otp="123").data["error"]["code"] == "mfa_invalid"
    code = now_code(secret)
    assert sign_in(otp=code).status_code == 200
    assert sign_in(otp=code).status_code == 401  # replayed
    assert sign_in(otp=recovery[0]).status_code == 200
    assert sign_in(otp=recovery[0]).status_code == 401  # single use


def test_wrong_codes_are_limited_even_with_the_right_password(hotel, outbox, settings):
    _, owner = hotel
    secret, _ = turn_on(owner)
    settings.LOGIN_MAX_ATTEMPTS = 3
    for _ in range(3):
        assert sign_in(otp="999").status_code == 401
    assert sign_in(otp=now_code(secret)).status_code == 429


def test_reset_does_not_remove_two_step(hotel, outbox):
    _, owner = hotel
    turn_on(owner)
    ask()
    assert confirm(emailed_token(outbox)).status_code == 200
    assert sign_in(NEW).data["error"]["code"] == "mfa_required"


def test_turning_it_off_needs_password_and_code(hotel, outbox):
    _, owner = hotel
    _, recovery = turn_on(owner)
    client = api(owner)
    off = "/api/v1/auth/mfa/disable/"
    assert client.post(off, {"password": "wrong", "code": recovery[0]}, format="json").status_code == 400
    assert client.post(off, {"password": OLD, "code": "nope"}, format="json").status_code == 400
    assert client.post(off, {"password": OLD, "code": recovery[0]}, format="json").status_code == 200
    assert sign_in().status_code == 200


def test_a_manager_can_reset_staff_two_step_but_not_their_own_or_another_hotels(hotel, outbox):
    tenant, owner = hotel
    other_hotel, other_owner = make_hotel("Reef", "reef", "owner@reef.test")
    role = Role.objects.get(tenant=tenant, code="receptionist")
    staff = User.objects.create_user("rita@palm.test", OLD, tenant=tenant, role=role, full_name="Rita")
    turn_on(staff)
    turn_on(owner)
    url = "/api/v1/staff/{}/reset-two-step/"
    assert api(other_owner).post(url.format(staff.pk)).status_code == 404
    assert api(owner).post(url.format(owner.pk)).status_code == 400
    assert api(owner).post(url.format(staff.pk)).status_code == 200
    assert sign_in(email="rita@palm.test").status_code == 200


def test_operator_command_turns_it_off(hotel, outbox):
    _, owner = hotel
    turn_on(owner)
    call_command("reset_two_step", "owner@palm.test", "--hotel", "palm", stdout=io.StringIO())
    assert sign_in().status_code == 200
