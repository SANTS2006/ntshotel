from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from .test_security import bearer, hotel, sign_in  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db
URL = "/api/v1/auth/me/avatar/"


@pytest.fixture(autouse=True)
def local_media(settings, tmp_path):
    """Never send test pictures to a real image host."""
    settings.MEDIA_ROOT = tmp_path
    settings.STORAGES = {**settings.STORAGES, "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}}


def picture(name="me.png", size=(900, 600), kind="PNG"):
    out = BytesIO()
    Image.new("RGB", size, "teal").save(out, kind)
    return SimpleUploadedFile(name, out.getvalue(), content_type=f"image/{kind.lower()}")


def test_a_person_sets_replaces_and_removes_their_own_picture(hotel, tmp_path):
    client = bearer(sign_in().data["access"])
    assert client.get("/api/v1/auth/me/").data["avatar"] is None

    first = client.post(URL, {"avatar": picture()}, format="multipart")
    assert first.status_code == 200, first.data
    assert first.data["avatar"].startswith("/media/avatars/") and first.data["avatar"].endswith(".jpg")
    stored = list(tmp_path.rglob("*.jpg"))
    assert len(stored) == 1 and Image.open(stored[0]).size == (512, 512)

    second = client.post(URL, {"avatar": picture(kind="JPEG", name="b.jpg")}, format="multipart")
    assert second.data["avatar"] != first.data["avatar"]
    assert len(list(tmp_path.rglob("*.jpg"))) == 1  # the replaced file is gone

    assert client.delete(URL).data["avatar"] is None
    assert not list(tmp_path.rglob("*.jpg"))


def test_only_real_images_are_taken_and_only_from_someone_signed_in(hotel, tmp_path):
    client = bearer(sign_in().data["access"])
    fake = SimpleUploadedFile("me.png", b"<svg onload=alert(1)>", content_type="image/png")
    assert client.post(URL, {"avatar": fake}, format="multipart").status_code == 400
    assert client.post(URL, {}, format="multipart").status_code == 400
    assert client.post(URL, {"avatar": picture(kind="GIF", name="a.gif")}, format="multipart").status_code == 400
    assert bearer("nonsense").post(URL, {"avatar": picture()}, format="multipart").status_code == 401
    assert not list(tmp_path.rglob("*.*"))


def test_the_staff_list_shows_pictures(hotel):
    client = bearer(sign_in().data["access"])
    url = client.post(URL, {"avatar": picture()}, format="multipart").data["avatar"]
    people = client.get("/api/v1/staff/").data
    people = people["results"] if isinstance(people, dict) else people
    assert url in [p["avatar"] for p in people]
