import io
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.tests.test_core import make_hotel
from apps.core.storage import CloudinaryImageStorage
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db


def png_bytes(size=(10, 10)):
    buf = io.BytesIO()
    Image.new("RGB", size, "red").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def room_and_admin():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price=10)
    return Room.objects.create(tenant=t, branch=main, category=cat, number="1"), admin


def upload(admin, room, f):
    c = APIClient()
    c.force_authenticate(admin)
    return c.post(f"/api/v1/rooms/{room.id}/images/", {"image": f}, format="multipart")


def test_valid_image_accepted(room_and_admin):
    room, admin = room_and_admin
    r = upload(admin, room, SimpleUploadedFile("a.png", png_bytes(), "image/png"))
    assert r.status_code == 201, r.data
    assert room.images.count() == 1


def test_non_image_and_disguised_files_rejected(room_and_admin):
    room, admin = room_and_admin
    assert upload(admin, room, SimpleUploadedFile("a.png", b"<script>alert(1)</script>", "image/png")).status_code == 400
    assert upload(admin, room, SimpleUploadedFile("a.png", b"GIF89a" + b"0" * 20, "image/png")).status_code == 400
    assert room.images.count() == 0


def test_oversized_image_rejected(room_and_admin, settings):
    room, admin = room_and_admin
    with mock.patch("apps.core.validators.MAX_IMAGE_BYTES", 100):
        assert upload(admin, room, SimpleUploadedFile("a.png", png_bytes((200, 200)), "image/png")).status_code == 400


def test_cloudinary_storage_uploads_and_builds_url(settings):
    settings.CLOUDINARY_CLOUD_NAME, settings.CLOUDINARY_API_KEY, settings.CLOUDINARY_API_SECRET = "demo", "k", "s"
    with mock.patch("cloudinary.uploader.upload", return_value={"public_id": "rooms/abc123", "format": "png"}) as up:
        storage = CloudinaryImageStorage()
        name = storage.save("rooms/a.png", SimpleUploadedFile("a.png", png_bytes(), "image/png"))
    assert name == "rooms/abc123.png"
    assert up.call_args.kwargs["folder"] == "rooms" and up.call_args.kwargs["resource_type"] == "image"
    assert storage.url(name) == "https://res.cloudinary.com/demo/image/upload/rooms/abc123.png"
