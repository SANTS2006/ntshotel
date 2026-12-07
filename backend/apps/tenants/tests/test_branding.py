import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.tenants.models import Tenant

pytestmark = pytest.mark.django_db


def png(color="red"):
    out = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(out, "PNG")
    return SimpleUploadedFile("logo.png", out.getvalue(), content_type="image/png")


@pytest.fixture
def admin_client():
    admin = User.objects.create_superuser("root@x.test", "A-long-pass-2026!", full_name="Root")
    c = APIClient()
    c.force_authenticate(admin)
    return c


def test_platform_onboards_with_logo_and_colours_then_edits(admin_client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    body = {"name": "Palm Bay", "country": "Sierra Leone", "city": "Freetown", "address": "1 Beach Rd", "currency": "SLE",
            "timezone": "Africa/Freetown", "admin_name": "Ada", "admin_email": "ada@palm.test", "category": "hotel",
            "primary_color": "#112233", "secondary_color": "#aabbcc", "logo": png()}
    r = admin_client.post("/api/v1/tenants/", body, format="multipart")
    assert r.status_code == 201, r.data
    t = Tenant.objects.get(slug="palm-bay")
    assert t.primary_color == "#112233" and t.secondary_color == "#aabbcc" and t.logo
    r = admin_client.patch(f"/api/v1/tenants/{t.id}/", {"name": "Palm Bay Resort", "primary_color": "#445566", "city": "Bo"}, format="multipart")
    assert r.status_code == 200, r.data
    t.refresh_from_db()
    assert (t.name, t.primary_color, t.city) == ("Palm Bay Resort", "#445566", "Bo")
    assert admin_client.patch(f"/api/v1/tenants/{t.id}/", {"primary_color": "red"}, format="multipart").status_code == 400


def test_hotel_manifest_and_icon_carry_only_that_hotel():
    make_hotel("Sunrise Palace", "sunrise", "a@sun.test")
    c = APIClient()
    m = c.get("/api/v1/public/hotels/sunrise/manifest/")
    assert m.status_code == 200
    data = m.json()
    assert data["name"] == "Sunrise Palace" and "NTS Hospitality Hub" not in str(data)
    icon = c.get("/api/v1/public/hotels/sunrise/icon.png?size=192")
    assert icon.status_code == 200 and icon["Content-Type"] == "image/png"
    assert Image.open(io.BytesIO(icon.content)).size == (192, 192)
    assert c.get("/api/v1/public/hotels/missing/manifest/").status_code == 404


def test_system_health_is_for_the_platform_admin_only(admin_client, settings):
    settings.MONIME_ACCESS_TOKEN = "tok-never-shown-123"
    r = admin_client.get("/api/v1/platform/health/")
    assert r.status_code == 200, r.data
    names = {c["name"] for c in r.data["checks"]}
    assert {"Database", "Cache", "Database migrations", "Email (Brevo)"} <= names
    assert r.data["checks"][0]["status"] == "ok" and "hotels_active" in r.data["figures"]
    assert "tok-never-shown-123" not in str(r.data)
    _, owner = make_hotel("Palm", "palm", "o@palm.test")
    c = APIClient()
    c.force_authenticate(owner)
    assert c.get("/api/v1/platform/health/").status_code == 403
    assert APIClient().get("/api/v1/platform/health/").status_code in (401, 403)


def test_currency_defaults_to_sle_and_a_company_may_choose_its_own():
    from apps.tenants.models import Tenant as T
    assert T._meta.get_field("currency").default == "SLE"
    t, owner = make_hotel("Palm", "palm", "o@palm.test")
    c = APIClient()
    c.force_authenticate(owner)
    ok = c.patch("/api/v1/hotel/settings/", {"currency": "USD"}, format="json")
    assert ok.status_code == 200 and ok.data["currency"] == "USD", ok.data
    assert c.patch("/api/v1/hotel/settings/", {"currency": "XYZ"}, format="json").status_code == 400
