import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
http_application = get_asgi_application()  # must run before importing code that touches models

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from django.urls import path  # noqa: E402

from apps.guestcare.realtime import NotificationConsumer  # noqa: E402

application = ProtocolTypeRouter({
    "http": http_application,
    "websocket": URLRouter([path("ws/notifications/", NotificationConsumer.as_asgi())]),
})
