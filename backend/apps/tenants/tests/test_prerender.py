"""Public addresses answer with real content in the HTML; hotel text cannot break out of it."""
import json
import re

import pytest

from apps.reports.tests.test_phase10 import _c, api, hotel  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db
SHELL = ('<!doctype html><html><head><meta name="description" content="generic" /><title>App</title></head>'
         '<body><div id="root"></div><script type="module" src="/assets/x.js"></script></body></html>')
EVIL = '</script><script>alert(1)</script>'


@pytest.fixture
def built(tmp_path, settings):
    (tmp_path / "index.html").write_text(SHELL, encoding="utf-8")
    settings.FRONTEND_DIST = str(tmp_path)
    settings.FRONTEND_URL = "https://stay.example"


def test_hotel_pages_carry_their_content_safely(built):
    h = hotel()
    h["t"].description = "Quiet rooms by the sea " + EVIL
    h["t"].save()
    r = api().get("/hotels/hotel-a")
    page = r.content.decode()
    assert r.status_code == 200 and "<title>Hotel A</title>" in page and "Quiet rooms by the sea" in page
    assert "<script>alert" not in page and 'content="generic"' not in page and "/assets/x.js" in page
    assert '<link rel="canonical" href="https://stay.example/hotels/hotel-a">' in page
    data = json.loads(re.search(r'ld\+json">(.*?)</script>', page).group(1))
    assert data["@type"] == "Hotel" and data["description"].endswith(EVIL)
    room = h["rooms"][0]
    assert f"/hotels/hotel-a/rooms/{room.pk}" in api().get("/hotels/hotel-a/rooms").content.decode()
    for path in (f"/hotels/hotel-a/rooms/{room.pk}", "/hotels/hotel-a/about", "/hotels/hotel-a/gallery",
                 "/hotels/hotel-a/faq", "/hotels/hotel-a/contact", "/hotels/hotel-a/policies/cancellation",
                 "/", "/privacy", "/terms"):
        assert api().get(path).status_code == 200, path


def test_missing_suspended_and_other_hotels_rooms_are_not_found(built):
    a, b = hotel(), hotel("Hotel B", "hotel-b", "b@b.test")
    assert api().get(f"/hotels/hotel-a/rooms/{b['rooms'][0].pk}").status_code == 404
    assert api().get("/hotels/hotel-a/policies/secret").status_code == 404
    a["t"].status = "suspended"
    a["t"].save()
    r = api().get("/hotels/hotel-a")
    assert r.status_code == 404 and "noindex" in r.content.decode() and "Hotel A" not in r.content.decode()


def test_without_a_build_it_says_so(settings, tmp_path):
    settings.FRONTEND_DIST = str(tmp_path / "nowhere")
    assert api().get("/").status_code == 503
