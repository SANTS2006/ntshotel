"""Sending notifications outside the app, and keeping the record of what happened to each one."""
import logging
from html import escape

import requests
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import brevo, preferences
from .models import Delivery

logger = logging.getLogger(__name__)
Status = Delivery.Status


def _over_daily_limit(user, extra):
    today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    used = Delivery.objects.filter(notification__user=user, channel__in=preferences.PHONE_CHANNELS,
                                   created_at__gte=today).exclude(status=Status.SKIPPED).count()
    return used + extra >= settings.NOTIFICATION_DAILY_PAID_LIMIT


def _blocked(user, tenant, channel):
    """Why this message must not be sent, or ''."""
    reason = preferences.unavailable(tenant, channel)
    if not reason and not user.is_active:
        reason = "The account is not active."
    if not reason and channel in preferences.PHONE_CHANNELS and not preferences.phone_confirmed(user):
        reason = "The phone number has not been confirmed."
    return reason


def queue(notifications, skip=()):
    """Called inside the transaction that created the notifications; sends only after it commits."""
    rows, paid = [], {}
    for n in notifications:
        for channel in preferences.chosen(n.user, n.kind):
            if channel in skip:
                continue
            reason = _blocked(n.user, n.tenant, channel)
            if not reason and channel in preferences.PHONE_CHANNELS:
                if _over_daily_limit(n.user, paid.get(n.user_id, 0)):
                    reason = "Daily limit for text messages reached."
                else:
                    paid[n.user_id] = paid.get(n.user_id, 0) + 1
            rows.append(Delivery(tenant_id=n.tenant_id, notification=n, channel=channel, detail=reason,
                                 status=Status.SKIPPED if reason else Status.QUEUED))
    Delivery.objects.bulk_create(rows)
    for row in rows:
        if row.status == Status.QUEUED:
            transaction.on_commit(lambda pk=str(row.pk): send_delivery.delay(pk), robust=True)


def _send(delivery):
    n = delivery.notification
    user, tenant = n.user, n.tenant
    if delivery.channel == "email":
        html = f"<h2>{escape(tenant.name)}</h2><p><b>{escape(n.title)}</b></p><p>{escape(n.body)}</p>"
        return brevo.email(user.email, f"{tenant.name}: {n.title}", html, tenant.name)
    if delivery.channel == "sms":
        return brevo.sms(user.verified_phone, f"{tenant.name}: {n.title}. {n.body}".strip()[:160])
    return brevo.whatsapp(user.verified_phone)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_delivery(self, delivery_id):
    # claim it first, so a task delivered twice by the queue sends once
    if not Delivery.objects.filter(pk=delivery_id, status=Status.QUEUED).update(status=Status.SENDING):
        return "not queued"
    delivery = Delivery.objects.select_related("notification__user", "notification__tenant").get(pk=delivery_id)

    def finish(status, detail="", provider_id=""):
        delivery.status, delivery.detail, delivery.provider_id = status, detail[:200], provider_id
        delivery.save(update_fields=["status", "detail", "provider_id", "updated_at"])
        return status

    reason = _blocked(delivery.notification.user, delivery.notification.tenant, delivery.channel)
    if reason:
        return finish(Status.SKIPPED, reason)
    try:
        return finish(Status.SENT, provider_id=_send(delivery))
    except requests.RequestException as exc:
        code = getattr(exc.response, "status_code", None)
        logger.error("Brevo %s delivery %s failed: %s %s", delivery.channel, delivery_id, type(exc).__name__, code or "")
        # retry only when the message certainly was not accepted; after a read timeout it may have been
        never_arrived = isinstance(exc, requests.ConnectionError) or code == 429 or (code or 0) >= 500
        if never_arrived and self.request.retries < self.max_retries and not self.request.is_eager:
            finish(Status.QUEUED, "Waiting to try again.")
            raise self.retry(exc=exc)
        if code:
            return finish(Status.FAILED, f"Brevo refused it (HTTP {code}).")
        if never_arrived:
            return finish(Status.FAILED, "Brevo could not be reached.")
        return finish(Status.FAILED, "No answer from Brevo; it may or may not have been sent.")
