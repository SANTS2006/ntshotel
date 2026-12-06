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
    assert data["name"] == "Sunrise Palace" and "NTSHOTEL" not in str(data)
    icon = c.get("/api/v1/public/hotels/sunrise/icon.png?size=192")
    assert icon.status_code == 200 and icon["Content-Type"] == "image/png"
    assert Image.open(io.BytesIO(icon.content)).size == (192, 192)
    assert c.get("/api/v1/public/hotels/missing/manifest/").status_code == 404
