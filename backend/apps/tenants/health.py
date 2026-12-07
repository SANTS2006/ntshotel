"""System health for the platform administrator. Reports only whether things work or are set, never a secret's value."""
import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.core.permissions import IsPlatformAdmin, PasswordChangeNotPending
from apps.payments.models import Payment, Withdrawal

from .models import SiteMessage, Tenant


def _timed(fn):
    start = time.perf_counter()
    try:
        detail = fn()
        return "ok", detail, round((time.perf_counter() - start) * 1000)
    except Exception as exc:  # noqa: BLE001  the point is to report any failure, not to crash
        return "fail", type(exc).__name__, round((time.perf_counter() - start) * 1000)


def _database():
    with connection.cursor() as c:
        c.execute("SELECT 1")
    return connection.vendor


def _cache():
    cache.set("health-probe", "1", 10)
    if cache.get("health-probe") != "1":
        raise RuntimeError("cache did not keep a value")
    return "redis" if settings.REDIS_URL else "in memory"


def _migrations():
    pending = MigrationExecutor(connection).migration_plan(MigrationExecutor(connection).loader.graph.leaf_nodes())
    if pending:
        raise RuntimeError(f"{len(pending)} not applied")
    return "all applied"


def _setting(label, value, ok_text="configured", missing="not set"):
    return {"name": label, "status": "ok" if value else "warn", "detail": ok_text if value else missing}


class HealthView(APIView):
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    @extend_schema(responses={200: None})
    def get(self, request):
        checks = []
        for name, fn in (("Database", _database), ("Cache", _cache), ("Database migrations", _migrations)):
            status, detail, ms = _timed(fn)
            checks.append({"name": name, "status": status, "detail": detail, "ms": ms})
        checks += [
            _setting("Email (Brevo)", settings.BREVO_API_KEY, missing="no API key, emails are not sent"),
            _setting("Image storage (Cloudinary)", getattr(settings, "CLOUDINARY_CLOUD_NAME", "") or getattr(settings, "CLOUDINARY_STORAGE", {}).get("CLOUD_NAME"), missing="not set, uploads stay on this server's disk"),
            _setting("Payments (Monime access token)", settings.MONIME_ACCESS_TOKEN),
            _setting("Payments (Monime space)", settings.MONIME_SPACE_ID),
            _setting("Payments (Monime webhook secret)", settings.MONIME_WEBHOOK_SECRET, missing="not set, payment confirmations are refused"),
            _setting("Google sign-in", settings.GOOGLE_CLIENT_ID, missing="no client id, the Google button is hidden"),
            _setting("Background jobs", True, ok_text="in this process (no worker)" if settings.CELERY_TASK_ALWAYS_EAGER else "separate worker"),
            _setting("Secure mode", not settings.DEBUG, ok_text="debug is off", missing="debug is ON, do not use in production"),
        ]
        hotels = Tenant.objects.all()
        day = timezone.now() - timedelta(days=1)
        figures = {
            "hotels_active": hotels.filter(status=Tenant.Status.ACTIVE).count(),
            "hotels_suspended": hotels.exclude(status=Tenant.Status.ACTIVE).count(),
            "people": User.objects.filter(is_active=True).count(),
            "payments_to_review": Payment.objects.filter(needs_review=True, reviewed_at__isnull=True).count(),
            "withdrawals_open": Withdrawal.objects.filter(status__in=Withdrawal.OPEN).count(),
            "messages_unread": SiteMessage.objects.filter(status=SiteMessage.Status.NEW).count(),
            "new_people_24h": User.objects.filter(date_joined__gte=day).count(),
        }
        worst = "fail" if any(c["status"] == "fail" for c in checks) else "warn" if any(c["status"] == "warn" for c in checks) else "ok"
        return Response({"status": worst, "checked_at": timezone.now(), "checks": checks, "figures": figures,
                         "environment": "hosted" if getattr(settings, "HOSTED", False) else "local"})
