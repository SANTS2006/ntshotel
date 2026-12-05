"""The three Brevo calls used for notifications. Request shapes follow https://developers.brevo.com:
POST /v3/smtp/email, POST /v3/transactionalSMS/send, POST /v3/whatsapp/sendMessage."""
import requests
from django.conf import settings

BASE = "https://api.brevo.com/v3/"


def _post(path, payload):
    r = requests.post(BASE + path, json=payload, timeout=15,
                      headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"})
    r.raise_for_status()
    try:
        return str(r.json().get("messageId", ""))[:100]
    except (ValueError, AttributeError):
        return ""


def email(to, subject, html, sender_name):
    return _post("smtp/email", {"sender": {"email": settings.BREVO_SENDER_EMAIL, "name": sender_name},
                                "to": [{"email": to}], "subject": subject, "htmlContent": html})


def sms(to, content):
    return _post("transactionalSMS/send", {"sender": settings.BREVO_SMS_SENDER, "recipient": to,
                                           "content": content, "type": "transactional"})


def whatsapp(to):
    """Sends the configured template as it is. WhatsApp only allows approved templates to start a conversation."""
    return _post("whatsapp/sendMessage", {"contactNumbers": [int(to.lstrip("+"))],
                                          "senderNumber": settings.BREVO_WHATSAPP_SENDER,
                                          "templateId": settings.BREVO_WHATSAPP_TEMPLATE_ID})
