import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User

from .test_security import OLD, ask, bearer, hotel, outbox, sign_in  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db


def staff(tenant, email="two@palm.test", codes=("receptionist", "housekeeping_staff"), password=OLD):
    roles = [Role.objects.get(tenant=tenant, code=c) for c in codes]
    user = User.objects.create_user(email, password, tenant=tenant, role=roles[0], email_verified=True)
    user.roles.set(roles)
    return user


def signed_in(email="two@palm.test"):
    return bearer(sign_in(email=email).data["access"])


def test_only_the_active_role_grants_anything(hotel):
    tenant, _ = hotel
    staff(tenant)
    client = signed_in()
    me = client.get("/api/v1/auth/me/").data
    assert me["role"] == "receptionist" and {r["code"] for r in me["roles"]} == {"receptionist", "housekeeping_staff"}
    assert client.get("/api/v1/reservations/").status_code == 200

    switched = client.post("/api/v1/auth/switch-role/", {"role": "housekeeping_staff"}, format="json")
    assert switched.status_code == 200 and switched.data["role"] == "housekeeping_staff"
    assert "reservations.view" not in switched.data["permissions"]
    assert client.get("/api/v1/reservations/").status_code == 403  # the same session loses the other role's access

    assert client.post("/api/v1/auth/switch-role/", {"role": "receptionist"}, format="json").status_code == 200
    assert client.get("/api/v1/reservations/").status_code == 200


def test_nobody_switches_into_a_role_they_were_not_given(hotel):
    tenant, _ = hotel
    staff(tenant)
    client = signed_in()
    assert client.post("/api/v1/auth/switch-role/", {"role": "tenant_admin"}, format="json").status_code == 403
    assert client.get("/api/v1/auth/me/").data["role"] == "receptionist"


def test_an_administrator_assigns_several_roles(hotel):
    tenant, owner = hotel
    person = staff(tenant, codes=("receptionist",))
    admin = bearer(sign_in().data["access"])
    r = admin.post(f"/api/v1/staff/{person.pk}/roles/", {"roles": ["housekeeping_staff", "receptionist"]}, format="json")
    assert r.status_code == 200 and sorted(r.data["roles"]) == ["housekeeping_staff", "receptionist"]
    assert r.data["role"] == "receptionist"  # the active one stays while it is still listed
    r = admin.post(f"/api/v1/staff/{person.pk}/roles/", {"roles": ["housekeeping_staff"]}, format="json")
    assert r.data["role"] == "housekeeping_staff" and r.data["roles"] == ["housekeeping_staff"]
    # on their own account an owner may add roles that give nothing new, and may not drop one
    own = f"/api/v1/staff/{owner.pk}/roles/"
    assert admin.post(own, {"roles": ["tenant_admin", "receptionist"]}, format="json").status_code == 200
    assert admin.post(own, {"roles": ["receptionist"]}, format="json").status_code == 400


def test_a_quieter_role_does_not_make_a_senior_person_manageable(hotel):
    tenant, owner = hotel
    owner.roles.set([owner.role, Role.objects.get(tenant=tenant, code="receptionist")])
    owner.role = Role.objects.get(tenant=tenant, code="receptionist")
    owner.save()
    staff(tenant, "gm@palm.test", ("general_manager",))
    manager = signed_in("gm@palm.test")
    assert manager.post(f"/api/v1/staff/{owner.pk}/deactivate/").status_code == 400
    assert manager.post(f"/api/v1/staff/{owner.pk}/roles/", {"roles": ["receptionist"]}, format="json").status_code == 400


def test_sign_in_finds_the_hotel_from_the_account(hotel, outbox):
    tenant, _ = hotel
    assert sign_in(tenant="").status_code == 200
    assert sign_in(tenant="", password="wrong-password-here").status_code == 401
    from .test_core import make_hotel
    _, second = make_hotel("Reef", "reef", "owner@palm.test")
    second.set_password(OLD)
    second.save()
    both = sign_in(tenant="")
    assert both.status_code == 409 and {h["slug"] for h in both.data["error"]["hotels"]} == {"palm", "reef"}
    assert sign_in(tenant="", password="wrong-password-here").status_code == 401  # nothing is listed without the password
    assert sign_in(tenant="reef").status_code == 200
    assert ask(tenant="").status_code == 202 and len(outbox) == 2


def test_guesses_without_a_hotel_count_against_the_hotel_account(hotel, settings):
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        APIClient().post("/api/v1/auth/login/", {"email": "owner@palm.test", "password": "bad-guess"}, format="json")
    assert sign_in().status_code == 429
