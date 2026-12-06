"""Monime adapter, written against the official docs (API release caph.2025-08-23):
  POST/GET https://api.monime.io/v1/checkout-sessions ; webhooks signed `monime-signature: t=..,v1=<base64>`.
Only SLE and USD are supported; amounts are integers in minor units.
Monime documents no refund API; a refund is an ordinary payout (POST/GET /v1/payouts) to the guest's mobile money."""
import base64
import hashlib
import hmac
import time
from decimal import Decimal

import requests
from django.conf import settings

API = "https://api.monime.io/v1"
VERSION = "caph.2025-08-23"
SUPPORTED_CURRENCIES = {"SLE", "USD"}
MAX_AGE_SECONDS, MAX_FUTURE_SECONDS = 300, 60


class MonimeError(Exception):
    """`definite` means Monime answered and refused: nothing happened. Otherwise the outcome is unknown."""

    def __init__(self, message, *, definite=False):
        super().__init__(message)
        self.definite = definite


def is_configured():
    return bool(settings.MONIME_ACCESS_TOKEN and settings.MONIME_SPACE_ID)


def to_minor(amount):
    return int((Decimal(amount) * 100).to_integral_value())


def _request(method, path, *, idempotency_key=None, json=None):
    if not is_configured():
        raise MonimeError("Monime is not configured.")
    headers = {"Authorization": f"Bearer {settings.MONIME_ACCESS_TOKEN}", "Monime-Space-Id": settings.MONIME_SPACE_ID,
               "Monime-Version": VERSION}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key[:64]
    try:
        r = requests.request(method, f"{API}{path}", headers=headers, json=json, timeout=20)
        r.raise_for_status()
        body = r.json()
    except (requests.RequestException, ValueError) as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        definite = code is not None and 400 <= code < 500 and code not in (408, 409, 429)
        raise MonimeError(f"Monime request failed ({type(exc).__name__}).", definite=definite) from exc  # never echo bodies
    if not body.get("success") or not isinstance(body.get("result"), dict):
        raise MonimeError("Monime rejected the request.")
    return body["result"]


def create_checkout_session(*, payment, title, success_url, cancel_url, financial_account_id=None, color=None):
    body = {
        "name": title[:150],
        "reference": payment.reference,
        "successUrl": success_url,
        "cancelUrl": cancel_url,
        "lineItems": [{"type": "custom", "name": title[:100], "quantity": 1,
                       "price": {"currency": payment.currency, "value": to_minor(payment.amount)}}],
        "metadata": {"paymentReference": payment.reference},
    }
    if financial_account_id:
        body["financialAccountId"] = financial_account_id
    if color:
        body["brandingOptions"] = {"primaryColor": color}
    return _request("POST", "/checkout-sessions", idempotency_key=payment.id.hex, json=body)


def get_checkout_session(session_id):
    if not session_id.replace("-", "").replace("_", "").isalnum():
        raise MonimeError("Invalid session id.")
    return _request("GET", f"/checkout-sessions/{session_id}")


def session_total_minor(session):
    """(currency, total) from the session's line items, or None if it can't be established."""
    items = (session.get("lineItems") or {}).get("data") or []
    currencies = {i.get("price", {}).get("currency") for i in items}
    if len(currencies) != 1:
        return None
    return currencies.pop(), sum(int(i["price"]["value"]) * int(i.get("quantity", 1)) for i in items)


def verify_signature(raw_body: bytes, header: str, *, now=None):
    """HS256: base64(HMAC-SHA256(secret, f"{t}_{raw_body}")). Rejects stale/future timestamps."""
    secret = settings.MONIME_WEBHOOK_SECRET
    if not secret or not header:
        return False
    parts = dict(p.strip().split("=", 1) for p in header.split(",") if "=" in p)
    t, sig = parts.get("t"), parts.get("v1")
    if not t or not sig or not t.isdigit():
        return False
    now = now or time.time()
    if now - int(t) > MAX_AGE_SECONDS or int(t) - now > MAX_FUTURE_SECONDS:
        return False
    expected = base64.b64encode(hmac.new(secret.encode(), t.encode() + b"_" + raw_body, hashlib.sha256).digest())
    return hmac.compare_digest(expected, sig.encode())


MOMO_PROVIDERS = ("m17", "m18")  # the ids Monime's API accepts for mobile money payouts; m17 is Orange Money


def create_payout(*, payout, financial_account_id, kind="refundPayout"):
    body = {
        "amount": {"currency": payout.currency, "value": to_minor(payout.amount)},
        "destination": {"type": "momo", "providerId": payout.provider_id, "phoneNumber": payout.phone},
        "source": {"financialAccountId": financial_account_id},
        "metadata": {kind: payout.id.hex},
    }
    return _request("POST", "/payouts", idempotency_key=payout.id.hex, json=body)


def get_payout(payout_id):
    if not payout_id.replace("-", "").replace("_", "").isalnum():
        raise MonimeError("Invalid payout id.", definite=True)
    return _request("GET", f"/payouts/{payout_id}")
