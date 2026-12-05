import re

import pytest
import requests
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_security import hotel, sign_in, bearer, _clear_cache  # noqa: F401  (fixtures)
from apps.guestcare.services import notify_user
from apps.notifications import brevo, preferences, tasks
from apps.notifications.models import Delivery

pytestmark = pytest.mark.django_db

PREFS = "/api/v1/notifications/preferences/"


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(brevo, "email", lambda to, subject, html, name: out.append(("email", to, subject)) or "e1")
    monkeypatch.setattr(brevo, "sms", lambda to, content: out.append(("sms", to, content)) or "s1")
    monkeypatch.setattr(brevo, "whatsapp", lambda to: out.append(("whatsapp", to)) or "w1")
    return out


@pytest.fixture
def configured(settings, hotel):
    settings.BREVO_API_KEY = "k"
    settings.BREVO_SMS_SENDER = "Hotel"
    settings.BREVO_WHATSAPP_SENDER = "23276000000"
    settings.BREVO_WHATSAPP_TEMPLATE_ID = 7
    tenant, owner = hotel
    tenant.settings = {**tenant.settings, "notify_sms": True, "notify_whatsapp": True}
    tenant.save()
    owner.phone = "+232 76 123-456"
    owner.save()
    return tenant, owner


def me():
    return bearer(sign_in().data["access"])


def choose(client, **categories):
    return client.put(PREFS, {"preferences": categories}, format="json")


def tell(owner, capture, kind="booking_created"):
    with capture(execute=True):
        notify_user(User.objects.get(pk=owner.pk), kind, "A booking", "BK-1")


def confirm_phone(client, sent):
    assert client.post("/api/v1/notifications/phone-code/").status_code == 200
    code = re.search(r"code is (\d{6})", sent[-1][2]).group(1)
    return client.post("/api/v1/notifications/phone-verify/", {"code": code}, format="json")


def test_nothing_leaves_the_app_unless_someone_asks_for_it(configured, sent, django_capture_on_commit_callbacks):
    tell(configured[1], django_capture_on_commit_callbacks)
    assert sent == [] and not Delivery.objects.exists()


def test_chosen_channels_get_a_copy_and_its_status_is_kept(configured, sent, django_capture_on_commit_callbacks):
    tenant, owner = configured
    client = me()
    assert choose(client, bookings=["sms"]).status_code == 400  # number not confirmed yet
    assert confirm_phone(client, sent).data["phone_confirmed"] is True
    sent.clear()
    assert choose(client, bookings=["email", "sms", "whatsapp"]).status_code == 200
    tell(owner, django_capture_on_commit_callbacks)
    assert sorted(m[0] for m in sent) == ["email", "sms", "whatsapp"]
    assert ("whatsapp", "+23276123456") in sent
    rows = client.get("/api/v1/notifications/").data["results"][0]["deliveries"]
    assert {(r["channel"], r["status"]) for r in rows} == {("email", "sent"), ("sms", "sent"), ("whatsapp", "sent")}
    sent.clear()
    tell(owner, django_capture_on_commit_callbacks, kind="shift_added")  # a category that was not chosen
    assert sent == []


def test_a_changed_number_must_be_confirmed_again(configured, sent, django_capture_on_commit_callbacks):
    tenant, owner = configured
    client = me()
    confirm_phone(client, sent)
    choose(client, bookings=["sms"])
    User.objects.filter(pk=owner.pk).update(phone="+23277999999")
    sent.clear()
    tell(owner, django_capture_on_commit_callbacks)
    assert sent == []
    row = Delivery.objects.get()
    assert row.status == "skipped" and "not been confirmed" in row.detail


def test_wrong_codes_run_out(configured, sent):
    client = me()
    client.post("/api/v1/notifications/phone-code/")
    code = re.search(r"code is (\d{6})", sent[-1][2]).group(1)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert client.post("/api/v1/notifications/phone-verify/", {"code": wrong}, format="json").status_code == 400
    assert client.post("/api/v1/notifications/phone-verify/", {"code": code}, format="json").status_code == 400


def test_one_number_cannot_be_flooded(configured, sent):
    client = me()
    statuses = [client.post("/api/v1/notifications/phone-code/").status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]


def test_channels_the_hotel_has_not_turned_on_cannot_be_chosen(configured, sent):
    tenant, _ = configured
    tenant.settings = {**tenant.settings, "notify_sms": False}
    tenant.save()
    client = me()
    channels = {c["key"]: c for c in client.get(PREFS).data["channels"]}
    assert channels["email"]["available"] and not channels["sms"]["available"] and not channels["whatsapp"]["available"]
    assert choose(client, bookings=["sms"]).status_code == 400
    assert client.post("/api/v1/notifications/phone-code/").status_code == 400
    assert sent == []


def test_texts_have_a_daily_limit_but_email_does_not(configured, sent, settings, django_capture_on_commit_callbacks):
    tenant, owner = configured
    settings.NOTIFICATION_DAILY_PAID_LIMIT = 2
    client = me()
    confirm_phone(client, sent)
    choose(client, bookings=["email", "sms"])
    sent.clear()
    for _ in range(3):
        tell(owner, django_capture_on_commit_callbacks)
    assert [m[0] for m in sent].count("sms") == 2 and [m[0] for m in sent].count("email") == 3
    assert Delivery.objects.get(status="skipped").channel == "sms"


def test_a_refused_message_is_recorded_without_breaking_anything(configured, monkeypatch, django_capture_on_commit_callbacks):
    def refuse(*args):
        response = requests.Response()
        response.status_code = 400
        raise requests.HTTPError(response=response)

    monkeypatch.setattr(brevo, "email", refuse)
    tenant, owner = configured
    choose(me(), bookings=["email"])
    tell(owner, django_capture_on_commit_callbacks)
    row = Delivery.objects.get()
    assert row.status == "failed" and "400" in row.detail
    assert tasks.send_delivery(str(row.pk)) == "not queued"  # never sent twice


def test_each_person_changes_only_their_own_choices(configured):
    assert APIClient().get(PREFS).status_code == 401
    client = me()
    assert choose(client, nonsense=["email"]).status_code == 400
    assert choose(client, bookings=["pigeon"]).status_code == 400


@pytest.mark.parametrize("kind,category", [
    ("booking_refund", "payments"), ("booking_created", "bookings"), ("review_added", "staff"),
    ("review_submitted", "bookings"), ("sale_payment", "payments"), ("task_assigned", "operations"),
    ("leave_requested", "staff"), ("something_new", "other"),
])
def test_kinds_fall_into_the_right_category(kind, category):
    assert preferences.category_of(kind) == category


def test_requests_to_brevo_match_its_documented_shapes(settings, monkeypatch):
    calls = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"messageId": 5}

    monkeypatch.setattr(brevo.requests, "post", lambda url, json, timeout, headers: calls.append((url, json)) or Reply())
    settings.BREVO_SMS_SENDER, settings.BREVO_WHATSAPP_SENDER, settings.BREVO_WHATSAPP_TEMPLATE_ID = "Hotel", "232", 7
    assert brevo.sms("+23276123456", "hi") == "5"
    brevo.whatsapp("+23276123456")
    assert calls[0] == ("https://api.brevo.com/v3/transactionalSMS/send",
                        {"sender": "Hotel", "recipient": "+23276123456", "content": "hi", "type": "transactional"})
    assert calls[1] == ("https://api.brevo.com/v3/whatsapp/sendMessage",
                        {"contactNumbers": [23276123456], "senderNumber": "232", "templateId": 7})
