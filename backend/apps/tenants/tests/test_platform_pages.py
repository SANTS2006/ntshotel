"""Only the platform operator writes the platform's privacy policy and terms; nothing is invented before then."""
import pytest

from apps.accounts.models import User
from apps.reports.tests.test_phase10 import PW, _c, api, hotel  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db


def test_platform_pages():
    h = hotel()
    owner = User.objects.create_superuser("root@platform.test", PW)
    url = "/api/v1/public/platform/pages/privacy/"
    assert api().get(url).json() == {"key": "privacy", "body": "", "updated_at": None}
    assert "/privacy" not in api().get("/sitemaps/platform.xml").content.decode()
    for who in (None, h["admin"], h["cust"]):
        r = api(who).put("/api/v1/platform/pages/privacy/", {"body": "Mine"}, format="json")
        assert r.status_code in (401, 403)
    assert api(owner).put("/api/v1/platform/pages/privacy/", {"body": "We keep little."}, format="json").status_code == 200
    assert api().get(url).json()["body"] == "We keep little."
    assert "/privacy</loc>" in api().get("/sitemaps/platform.xml").content.decode()
    assert api(owner).put("/api/v1/platform/pages/cookies/", {"body": "x"}, format="json").status_code == 404
    assert api().get("/api/v1/public/platform/pages/cookies/").status_code == 404
