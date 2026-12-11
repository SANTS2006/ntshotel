import hashlib
import hmac
import json
import time
from base64 import b64encode

import pytest
from cryptography.fernet import Fernet
from django.test import override_settings
from rest_framework.test import APIClient

from apps.payments import monime
from apps.tenants.models import TenantMonime

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db
KEY = Fernet.generate_key().decode()
BODY = {"space_id": "spc-palm", "access_token": "tok-PALM-secret", "webhook_secret": "whsec-PALM"}


def sign(raw, secret):
    t = str(int(time.time()))
    return f"t={t},v1=" + b64encode(hmac.new(secret.encode(), t.encode() + b"_" + raw, hashlib.sha256).digest()).decode()


def test_credentials_are_encrypted_never_returned_and_used_only_by_their_hotel(two_hotels, monkeypatch):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    url = f"/api/v1/tenants/{palm.pk}/monime-credentials/"
    with override_settings(MONIME_CREDENTIALS_KEY=""):
        assert c.post(url, BODY, format="json").status_code == 400  # no key set: nothing is stored
    with override_settings(MONIME_CREDENTIALS_KEY=KEY, MONIME_SPACE_ID="shared", MONIME_ACCESS_TOKEN="shared-token"):
        assert as_user(owner).post(url, BODY, format="json").status_code == 403
        r = c.post(url, BODY, format="json")
        assert r.status_code == 200 and r.data["own_space"] and "tok-PALM" not in json.dumps(r.data, default=str) and "whsec" not in json.dumps(r.data, default=str)
        row = TenantMonime.objects.get(tenant=palm)
        assert "tok-PALM" not in row.token_encrypted and "whsec-PALM" not in row.webhook_secret_encrypted  # encrypted at rest
        seen = []
        monkeypatch.setattr(monime.requests, "request", lambda m, u, headers=None, **k: seen.append(headers) or type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: {"success": True, "result": {}}})())
        monime.ping(tenant=palm)
        monime.ping(tenant=reef)
        assert seen[0]["Authorization"] == "Bearer tok-PALM-secret" and seen[0]["Monime-Space-Id"] == "spc-palm"
        assert seen[1]["Authorization"] == "Bearer shared-token"  # another hotel keeps the shared account
        rotated = c.post(url, {**BODY, "access_token": "tok-NEW"}, format="json")
        assert rotated.data["rotated_at"] and TenantMonime.objects.count() == 1
        assert c.delete(url).data["own_space"] is False


def test_each_hotels_webhook_is_signed_with_its_own_secret(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    body = json.dumps({"event": {"id": "e1", "name": "checkout_session.completed"}, "object": {"id": "nope"}}).encode()
    with override_settings(MONIME_CREDENTIALS_KEY=KEY):
        as_user(admin).post(f"/api/v1/tenants/{palm.pk}/monime-credentials/", BODY, format="json")
        anon = APIClient()
        url = "/api/v1/webhooks/monime/palm/"
        assert anon.post(url, body, content_type="application/json", HTTP_MONIME_SIGNATURE=sign(body, "wrong")).status_code == 401
        assert anon.post(url, body, content_type="application/json", HTTP_MONIME_SIGNATURE=sign(body, "whsec-PALM")).status_code == 404  # signed, but not a Palm payment
        assert anon.post("/api/v1/webhooks/monime/reef/", body, content_type="application/json", HTTP_MONIME_SIGNATURE=sign(body, "whsec-PALM")).status_code == 404  # Reef has no space of its own


def test_check_tells_a_refusal_from_an_outage(two_hotels, monkeypatch):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    with override_settings(MONIME_CREDENTIALS_KEY=KEY):
        c.post(f"/api/v1/tenants/{palm.pk}/monime-credentials/", BODY, format="json")
        url = f"/api/v1/tenants/{palm.pk}/monime-credentials/check/"
        monkeypatch.setattr(monime, "ping", lambda tenant=None: (_ for _ in ()).throw(monime.MonimeError("down")))
        assert c.post(url).status_code == 400 and TenantMonime.objects.get(tenant=palm).status == "unchecked"
        monkeypatch.setattr(monime, "ping", lambda tenant=None: (_ for _ in ()).throw(monime.MonimeError("no", definite=True)))
        assert c.post(url).data["status"] == "invalid"
        monkeypatch.setattr(monime, "ping", lambda tenant=None: [])
        assert c.post(url).data["status"] == "valid"
