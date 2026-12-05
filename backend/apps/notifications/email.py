"""Transactional email via Brevo (https://developers.brevo.com, POST /v3/smtp/email)."""
import logging
from html import escape

import requests
from celery import shared_task
from django.conf import settings

logger = logging.getLogger(__name__)
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_email_task(self, to_email, subject, html, sender_name=None):
    """Never log bodies: they can contain credentials/tokens."""
    if not settings.BREVO_API_KEY:
        logger.warning("BREVO_API_KEY not set; email to %s (%s) not sent.", to_email, subject)
        return "skipped"
    payload = {
        "sender": {"email": settings.BREVO_SENDER_EMAIL, "name": sender_name or settings.BREVO_SENDER_NAME},
        "to": [{"email": to_email}],
        "subject": subject,
        "htmlContent": html,
    }
    try:
        r = requests.post(BREVO_URL, json=payload, timeout=15,
                          headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"})
        r.raise_for_status()
    except requests.RequestException as exc:
        logger.error("Brevo send failed for %s: %s", to_email, type(exc).__name__)
        raise self.retry(exc=exc)
    return "sent"


def send_email(to_email, subject, html, sender_name=None):
    send_email_task.delay(to_email, subject, html, sender_name)


def branded(tenant, title, body_html):
    """The hotel's name, colour and logo around a message. `body_html` must already be escaped by the caller."""
    color = escape(tenant.primary_color or "#0f766e")
    url = tenant.logo.url if tenant.logo else ""
    # a mail program can only fetch a logo that has a full web address
    logo = f'<img src="{escape(url)}" alt="" height="40"><br>' if url.startswith("https://") else ""
    return (f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto">'
            f'<div style="border-bottom:3px solid {color};padding-bottom:8px">{logo}'
            f'<strong style="font-size:18px">{escape(tenant.name)}</strong></div>'
            f'<h2 style="color:{color}">{escape(title)}</h2>{body_html}</div>')


def send_receipt_email(entry):
    t = entry.tenant
    what = "refunded" if entry.entry == "refund" else "received"
    html = (f"<h2>{escape(t.name)}</h2><p>Hello {escape(entry.event.client_name)}, we {what} "
            f"<b>{entry.currency} {entry.amount}</b> for {escape(entry.event.title)}.</p>"
            f"<p>Receipt number: <b>{entry.number}</b></p>")
    send_email(entry.event.client_email, f"{t.name}: receipt {entry.number}", html, sender_name=t.name)
