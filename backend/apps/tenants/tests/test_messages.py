import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.notifications import email
from apps.notifications.email import send_email
from apps.tenants.models import SiteMessage

pytestmark = pytest.mark.django_db
CONTACT = {"name": "Ann Visitor", "email": "ann@x.test", "message": "Do you have rooms in May?", "consent": True}
FEEDBACK = {"rating": 4, "category": "rooms", "message": "Lovely stay", "name": "Ben"}


@pytest.fixture(autouse=True)
def fresh_throttle():
    from django.core.cache import cache
    cache.clear()


@pytest.fixture
def sent(monkeypatch):
    box = []
    monkeypatch.setattr(email.send_email_task, "delay", lambda *a, **k: box.append(a))
    return box


@pytest.fixture
def two_hotels():
    palm, palm_owner = make_hotel("Palm", "palm", "owner@palm.test")
    reef, reef_owner = make_hotel("Reef", "reef", "owner@reef.test")
    for t, mail in ((palm, "hello@palm.test"), (reef, "hello@reef.test")):
        t.contact_email = mail
        t.save()
    admin = User.objects.create_superuser("root@x.test", "A-long-pass-2026!", full_name="Root")
    return palm, palm_owner, reef, reef_owner, admin


def as_user(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_a_hotel_contact_message_needs_agreement_and_reaches_that_hotel(two_hotels, sent):
    anon = APIClient()
    assert anon.post("/api/v1/public/hotels/palm/contact/", {**CONTACT, "consent": False}, format="json").status_code == 400
    assert anon.post("/api/v1/public/hotels/palm/contact/", {**CONTACT, "email": "nope"}, format="json").status_code == 400
    assert anon.post("/api/v1/public/hotels/nowhere/contact/", CONTACT, format="json").status_code == 404
    assert anon.post("/api/v1/public/hotels/palm/contact/", CONTACT, format="json").status_code == 201
    msg = SiteMessage.objects.get()
    assert msg.tenant.slug == "palm" and msg.consent and msg.kind == "contact"
    to = {m[0] for m in sent}
    assert to == {"hello@palm.test"}  # not the platform: contact goes to the hotel
    assert "Palm" in sent[0][2] and "Do you have rooms in May?" in sent[0][2] and "ntshotel-email" in sent[0][2]


def test_html_in_a_message_is_never_passed_on(two_hotels, sent):
    APIClient().post("/api/v1/public/hotels/palm/contact/", {**CONTACT, "message": "<script>alert(1)</script>"}, format="json")
    assert "<script>" not in sent[0][2] and "&lt;script&gt;" in sent[0][2]


def test_each_hotel_reads_only_its_own_messages(two_hotels):
    palm, palm_owner, reef, reef_owner, admin = two_hotels
    anon = APIClient()
    anon.post("/api/v1/public/hotels/palm/contact/", CONTACT, format="json")
    anon.post("/api/v1/public/hotels/reef/feedback/", FEEDBACK, format="json")
    mine = as_user(palm_owner).get("/api/v1/contact-messages/").data["results"]
    assert [m["name"] for m in mine] == ["Ann Visitor"]
    assert as_user(palm_owner).get("/api/v1/feedback/").data["results"] == []
    assert [m["rating"] for m in as_user(reef_owner).get("/api/v1/feedback/").data["results"]] == [4]
    other = as_user(reef_owner).get(f"/api/v1/contact-messages/{SiteMessage.objects.get(kind='contact').pk}/")
    assert other.status_code == 404
    assert anon.get("/api/v1/feedback/").status_code == 401


def test_feedback_from_a_hotel_goes_to_the_platform_and_the_hotel(two_hotels, sent):
    palm, palm_owner, reef, reef_owner, admin = two_hotels
    assert APIClient().post("/api/v1/public/hotels/palm/feedback/", FEEDBACK, format="json").status_code == 201
    assert {m[0] for m in sent} == {"hello@palm.test", "root@x.test"}
    assert APIClient().post("/api/v1/public/hotels/palm/feedback/", {**FEEDBACK, "rating": 9}, format="json").status_code == 400
    everything = as_user(admin).get("/api/v1/platform/feedback/").data["results"]
    assert [(m["hotel"], m["rating"]) for m in everything] == [("Palm", 4)]
    assert as_user(palm_owner).get("/api/v1/platform/feedback/").status_code == 403


def test_the_platform_website_has_its_own_contact_and_feedback(two_hotels, sent, settings):
    palm, palm_owner, reef, reef_owner, admin = two_hotels
    settings.PLATFORM_CONTACT_EMAIL = "sales@ntshotel.test"
    anon = APIClient()
    assert anon.post("/api/v1/public/platform/contact/", CONTACT, format="json").status_code == 201
    assert anon.post("/api/v1/public/platform/feedback/", {"rating": 5}, format="json").status_code == 201
    assert {m[0] for m in sent} == {"sales@ntshotel.test", "root@x.test"}
    assert [m["message"] for m in as_user(admin).get("/api/v1/platform/contact-messages/").data["results"]] == ["Do you have rooms in May?"]
    assert as_user(palm_owner).get("/api/v1/contact-messages/").data["results"] == []
    read = as_user(admin).post(f"/api/v1/platform/contact-messages/{SiteMessage.objects.get(kind='contact').pk}/read/")
    assert read.data["status"] == "read"


def test_emails_wear_the_hotel_or_platform_look(two_hotels, sent, settings):
    palm = two_hotels[0]
    palm.primary_color, palm.address, palm.contact_phone = "#112233", "1 Beach Road", "+232 76 000000"
    palm.save()
    send_email("g@x.test", "Palm: your booking", "<h2>Palm</h2><p>Hi</p>", tenant=palm)
    send_email("g@x.test", "NTS Hospitality Hub: welcome", "<p>Hi</p>")
    hotel_mail, platform_mail = sent[0][2], sent[1][2]
    assert "#112233" in hotel_mail and "1 Beach Road" in hotel_mail and "+232 76 000000" in hotel_mail
    assert hotel_mail.count("Palm</h2>") == 0 and "/hotels/palm" in hotel_mail
    assert settings.PLATFORM_NAME in platform_mail and "#101b2d" in platform_mail and "#112233" not in platform_mail
