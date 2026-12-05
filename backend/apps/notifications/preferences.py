"""What can be sent outside the app, to whom, and what each person chose. In-app notifications are always on.

Security emails (sign-in codes, password and two-step changes) are not notifications and cannot be switched off.
"""
import re

from django.conf import settings

CATEGORIES = {"bookings": "Bookings and reviews", "payments": "Payments, refunds and shifts closed",
              "operations": "Tasks, requests, orders and stock", "staff": "Your rota, leave and reviews",
              "other": "Everything else"}
CUSTOMER_CATEGORIES = ("bookings", "payments")
CHANNELS = ("email", "sms", "whatsapp")
PHONE_CHANNELS = ("sms", "whatsapp")

_PAYMENTS = ("payment", "refund", "booking_refund", "sale_", "shift_closed", "payout_", "payroll_")
_STAFF = ("shift_added", "shift_removed", "leave_", "review_added")
_BOOKINGS = ("booking_", "review_", "event_")
_OPERATIONS = ("task_", "maintenance_", "service_", "order_", "complaint", "low_stock", "purchase_")


def category_of(kind):
    # order matters: booking_refund is about money, review_added is about a staff appraisal
    for name, prefixes in (("payments", _PAYMENTS), ("staff", _STAFF), ("bookings", _BOOKINGS),
                           ("operations", _OPERATIONS)):
        if kind.startswith(prefixes):
            return name
    return "other"


def categories_for(user):
    if user.tenant_id is None:
        return ()
    return CUSTOMER_CATEGORIES if user.is_customer else tuple(CATEGORIES)


def e164(phone):
    """The number in international form (+23276123456), or '' if it is not one."""
    cleaned = re.sub(r"[ ()-]", "", phone or "")
    return cleaned if re.fullmatch(r"\+[1-9]\d{6,14}", cleaned) else ""


def unavailable(tenant, channel):
    """Why this channel cannot be used at this hotel, or '' when it can."""
    if not settings.BREVO_API_KEY:
        return "Not set up on this system."
    if channel == "email":
        return ""
    if tenant is None or not tenant.settings.get(f"notify_{channel}"):
        return "This hotel has not turned it on."
    # numbers are confirmed by SMS, so WhatsApp needs SMS to be working too
    if not settings.BREVO_SMS_SENDER:
        return "Not set up on this system."
    if channel == "whatsapp":
        if not (settings.BREVO_WHATSAPP_SENDER and settings.BREVO_WHATSAPP_TEMPLATE_ID):
            return "Not set up on this system."
        return unavailable(tenant, "sms")
    return ""


def phone_confirmed(user):
    number = e164(user.phone)
    return bool(number) and number == user.verified_phone


def chosen(user, kind):
    picked = (user.notification_prefs or {}).get(category_of(kind), [])
    return [c for c in CHANNELS if c in picked]
