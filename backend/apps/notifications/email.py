"""Transactional email via Brevo (https://developers.brevo.com, POST /v3/smtp/email)."""
import logging
import re
from html import escape

import requests
from celery import shared_task
from django.conf import settings

logger = logging.getLogger(__name__)
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_email_task(self, to_email, subject, html, sender_name=None, reply_to=None):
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
    if reply_to:
        payload["replyTo"] = {"email": reply_to}
    try:
        r = requests.post(BREVO_URL, json=payload, timeout=15,
                          headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"})
        r.raise_for_status()
    except requests.RequestException as exc:
        logger.error("Brevo send failed for %s: %s", to_email, type(exc).__name__)
        raise self.retry(exc=exc)
    return "sent"


MARK = "<!--ntshotel-email-->"
NAVY, GOLD = "#101b2d", "#c6a46c"


def _ink_on(color):
    """White or dark text, whichever reads on this background colour."""
    try:
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return "#ffffff"
    return "#101b2d" if (0.299 * r + 0.587 * g + 0.114 * b) > 160 else "#ffffff"


def _shell(*, name, color, logo, title, body_html, site, footer_lines):
    """One layout for every message: coloured header with the sender's name and logo, the message, a footer."""
    ink = _ink_on(color)
    img = (f'<img src="{escape(logo)}" alt="" width="36" height="36" style="vertical-align:middle;margin-right:10px;'
           f'border-radius:8px;background:#fff;padding:2px">' if logo.startswith("https://") else "")
    foot = "<br>".join(footer_lines)
    return (f'{MARK}<div style="background:#f3f5f8;padding:24px 12px;font-family:Arial,Helvetica,sans-serif;color:#1b2a44">'
            f'<div style="max-width:600px;margin:auto;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e4e8ee">'
            f'<div style="background:{escape(color)};padding:18px 24px;color:{ink}">{img}'
            f'<a href="{escape(site)}" style="color:{ink};text-decoration:none;font-size:18px;font-weight:bold;vertical-align:middle">'
            f'{escape(name)}</a></div>'
            f'<div style="height:3px;background:{GOLD}"></div>'
            f'<div style="padding:24px"><h2 style="margin:0 0 14px;font-size:20px;color:#101b2d">{escape(title)}</h2>'
            f'<div style="font-size:15px;line-height:1.6">{body_html}</div></div>'
            f'<div style="padding:16px 24px;background:#f7f8fa;border-top:1px solid #e4e8ee;font-size:12px;line-height:1.6;color:#64748b">'
            f'{foot}</div></div></div>')


def platform_branded(title, body_html):
    """The platform's own look: its name, logo, website and contact details."""
    site = settings.FRONTEND_URL.rstrip("/")
    contact = [f'<a href="mailto:{escape(settings.PLATFORM_CONTACT_EMAIL)}" style="color:#64748b">{escape(settings.PLATFORM_CONTACT_EMAIL)}</a>'
               if settings.PLATFORM_CONTACT_EMAIL else "", escape(settings.PLATFORM_CONTACT_PHONE)]
    lines = [f"<b>{escape(settings.PLATFORM_NAME)}</b>: hotel and hostel management",
             " &middot; ".join(c for c in contact if c) or "", f'<a href="{escape(site)}" style="color:#64748b">{escape(site)}</a>']
    return _shell(name=settings.PLATFORM_NAME, color=NAVY, logo=f"{site}/logo-96.png", title=title, body_html=body_html,
                  site=site, footer_lines=[line for line in lines if line])


def branded(tenant, title, body_html):
    """A hotel's own look: its name, colour, logo, address and contact details. `body_html` must be escaped by the caller."""
    site = f"{settings.FRONTEND_URL.rstrip('/')}/hotels/{tenant.slug}"
    place = ", ".join(x for x in (tenant.address, tenant.city, tenant.country) if x)
    contact = []
    if tenant.contact_phone:
        contact.append(escape(tenant.contact_phone))
    if tenant.contact_email:
        contact.append(f'<a href="mailto:{escape(tenant.contact_email)}" style="color:#64748b">{escape(tenant.contact_email)}</a>')
    lines = [f"<b>{escape(tenant.name)}</b>" + (f", {escape(place)}" if place else ""), " &middot; ".join(contact),
             f'<a href="{escape(site)}" style="color:#64748b">{escape(site)}</a>']
    return _shell(name=tenant.name, color=tenant.primary_color or "#0f766e", logo=tenant.logo.url if tenant.logo else "",
                  title=title, body_html=body_html, site=site, footer_lines=[line for line in lines if line])


def send_email(to_email, subject, html, sender_name=None, tenant=None, reply_to=None):
    """Plain messages are put into the hotel's layout (or the platform's, with no hotel) before they are sent."""
    if MARK not in html:
        if tenant is not None:  # the layout already shows the name
            html = re.sub(rf"^\s*<h2>{re.escape(escape(tenant.name))}</h2>", "", html)
        title = subject.split(": ", 1)[-1]
        title = title[:1].upper() + title[1:]
        html = branded(tenant, title, html) if tenant is not None else platform_branded(title, html)
    if reply_to:
        send_email_task.delay(to_email, subject, html, sender_name, reply_to)
    else:
        send_email_task.delay(to_email, subject, html, sender_name)


def send_receipt_email(entry):
    t = entry.tenant
    what = "refunded" if entry.entry == "refund" else "received"
    html = (f"<h2>{escape(t.name)}</h2><p>Hello {escape(entry.event.client_name)}, we {what} "
            f"<b>{entry.currency} {entry.amount}</b> for {escape(entry.event.title)}.</p>"
            f"<p>Receipt number: <b>{entry.number}</b></p>")
    send_email(entry.event.client_email, f"{t.name}: receipt {entry.number}", html, sender_name=t.name, tenant=t)
