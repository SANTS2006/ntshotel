"""The public pages show what the hotel entered, only for active hotels, and nothing private."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.frontdesk import services as fd
from apps.reports.tests.test_phase10 import D, _c, api, book, hotel  # noqa: F401  (fixtures)
from apps.cashiering.testing import open_till
from apps.tenants.models import HotelPhoto, Tenant

pytestmark = pytest.mark.django_db

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
       b"\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82")


def photo():
    return SimpleUploadedFile("a.png", PNG, content_type="image/png")


def test_a_hotel_writes_its_own_pages_and_the_public_reads_them():
    h = hotel()
    anon = APIClient()
    before = anon.get("/api/v1/public/hotels/hotel-a/website/").data
    assert before["privacy_policy"] == "" and before["photos"] == [] and before["cancellation"]
    r = api(h["admin"]).patch("/api/v1/hotel/website/", {"privacy_policy": "We keep little.", "mission": "Rest"})
    assert r.status_code == 200
    assert api(h["admin"]).patch("/api/v1/hotel/website/", {"mission": "Sleep"}).data["privacy_policy"] == "We keep little."
    assert anon.get("/api/v1/public/hotels/hotel-a/website/").data["mission"] == "Sleep"
    assert api(h["cust"]).patch("/api/v1/hotel/website/", {"mission": "x"}).status_code == 403
    assert anon.patch("/api/v1/hotel/website/", {"mission": "x"}).status_code == 401


def test_gallery_photos_stay_with_their_hotel():
    a, b = hotel(), hotel("Hotel B", "hotel-b", "b@b.test")
    made = api(a["admin"]).post("/api/v1/website-photos/", {"image": photo(), "caption": "Lobby"}, format="multipart")
    assert made.status_code == 201, made.data
    assert HotelPhoto.objects.get().tenant == a["t"]
    assert api(b["admin"]).get("/api/v1/website-photos/").data["count"] == 0
    assert api(b["admin"]).delete(f"/api/v1/website-photos/{made.data['id']}/").status_code == 404
    shown = APIClient().get("/api/v1/public/hotels/hotel-a/website/").data["photos"]
    assert shown[0]["caption"] == "Lobby"
    assert APIClient().get("/api/v1/public/hotels/hotel-b/website/").data["photos"] == []


def test_room_pages_show_when_a_room_is_taken_without_saying_by_whom():
    h, other = hotel(), hotel("Hotel B", "hotel-b", "b@b.test")
    open_till(h["admin"])
    fd.check_in(book(h, ci=0, co=2), user=h["admin"])
    anon = APIClient()
    rooms = anon.get("/api/v1/public/hotels/hotel-a/rooms/").data
    assert len(rooms) == 3 and rooms[0]["price_per_night"] == "100.00"
    page = anon.get(f"/api/v1/public/hotels/hotel-a/rooms/{h['rooms'][0].pk}/")
    assert page.data["unavailable"] == [D(0).isoformat(), D(1).isoformat()]
    assert "HYPERLINK" not in str(page.data) and len(page.data["similar"]) == 2
    assert anon.get(f"/api/v1/public/hotels/hotel-a/rooms/{other['rooms'][0].pk}/").status_code == 404
    h["rooms"][1].is_active = False
    h["rooms"][1].save()
    assert anon.get(f"/api/v1/public/hotels/hotel-a/rooms/{h['rooms'][1].pk}/").status_code == 404


def test_a_suspended_hotel_disappears_from_the_site_and_the_sitemaps():
    hotel()
    anon = APIClient()
    assert "hotel-hotel-a.xml" in anon.get("/sitemap.xml").content.decode()
    assert "/hotels/hotel-a/rooms/" in anon.get("/sitemaps/hotel-hotel-a.xml").content.decode()
    Tenant.objects.filter(slug="hotel-a").update(status=Tenant.Status.SUSPENDED)
    assert "hotel-a" not in anon.get("/sitemap.xml").content.decode()
    for path in ("/sitemaps/hotel-hotel-a.xml", "/api/v1/public/hotels/hotel-a/website/",
                 "/api/v1/public/hotels/hotel-a/rooms/"):
        assert anon.get(path).status_code == 404


def test_robots_keeps_private_pages_out_and_platform_details_come_from_settings(settings):
    robots = APIClient().get("/robots.txt").content.decode()
    assert "Disallow: /app" in robots and "Sitemap: " in robots
    settings.PLATFORM_CONTACT_EMAIL, settings.PLATFORM_PRICING_TEXT = "hello@platform.test", ""
    info = APIClient().get("/api/v1/public/platform/").data
    assert info["contact_email"] == "hello@platform.test" and info["pricing"] == ""
