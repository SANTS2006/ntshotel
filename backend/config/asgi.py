import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
http_application = get_asgi_application()  # must run before importing code that touches models

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from django.conf import settings  # noqa: E402
from django.urls import path  # noqa: E402

from apps.core import scheduler  # noqa: E402
from apps.core.web import allowed_origins  # noqa: E402
from apps.guestcare.realtime import NotificationConsumer  # noqa: E402


def same_origin_only(app):
    """A WebSocket opened by a page of another site is closed before it reaches the consumer."""
    async def guard(scope, receive, send):
        if settings.ENFORCE_SAME_ORIGIN:
            sent = dict(scope.get("headers", [])).get(b"origin", b"").decode("latin-1").lower()
            if sent not in allowed_origins():
                await send({"type": "websocket.close", "code": 4403})
                return
        await app(scope, receive, send)
    return guard


if settings.RUN_SCHEDULER:
    scheduler.start()

application = ProtocolTypeRouter({
    "http": http_application,
    "websocket": same_origin_only(URLRouter([path("ws/notifications/", NotificationConsumer.as_asgi())])),
})
