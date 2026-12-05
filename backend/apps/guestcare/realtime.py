"""Live notification push over WebSocket (Channels).

Browsers cannot send an Authorization header on a WebSocket, and a long-lived JWT must not appear in a URL (URLs are
logged). The client therefore asks the REST API for a short-lived, single-use ticket and connects with that.
"""
import hashlib
import logging
import secrets
from urllib.parse import parse_qs

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.layers import get_channel_layer
from django.core.cache import cache

logger = logging.getLogger(__name__)
TICKET_SECONDS = 30


def _key(ticket):
    return "ws-ticket:" + hashlib.sha256(ticket.encode()).hexdigest()


def issue_ticket(user):
    ticket = secrets.token_urlsafe(32)
    cache.set(_key(ticket), str(user.pk), TICKET_SECONDS)
    return ticket


def redeem_ticket(ticket):
    from apps.accounts.models import User

    key = _key(ticket)
    user_id = cache.get(key)
    if not user_id or not cache.delete(key):  # delete() succeeds only once, so a ticket works once
        return None
    return User.objects.filter(pk=user_id, is_active=True).first()


def group_for(user_id):
    return f"user_{user_id.hex}"


def push(notifications):
    """Best effort: the stored row is the source of truth, so a broker outage never fails the request."""
    layer = get_channel_layer()
    if layer is None:
        return
    for n in notifications:
        data = {"id": str(n.pk), "kind": n.kind, "title": n.title, "body": n.body, "created_at": n.created_at.isoformat()}
        try:
            async_to_sync(layer.group_send)(group_for(n.user_id), {"type": "notify.message", "data": data})
        except Exception:
            logger.warning("Live notification push failed", exc_info=True)
            return


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    """Server-to-client only; each connection joins the group of exactly one user."""

    group = None

    async def connect(self):
        ticket = parse_qs(self.scope.get("query_string", b"").decode()).get("ticket", [""])[0]
        self.user = await database_sync_to_async(redeem_ticket)(ticket) if ticket else None
        if self.user is None:
            await self.close(code=4401)
            return
        self.group = group_for(self.user.pk)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def receive_json(self, content, **kwargs):
        pass

    async def notify_message(self, event):
        from apps.accounts.models import User

        if not await database_sync_to_async(User.objects.filter(pk=self.user.pk, is_active=True).exists)():
            await self.close(code=4403)  # account deactivated while connected
            return
        await self.send_json(event["data"])
