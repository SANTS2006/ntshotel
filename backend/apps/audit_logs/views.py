"""Reading the audit log. There is no way to write, change or delete it from here."""
from datetime import datetime, time, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import mixins, serializers, viewsets
from rest_framework.exceptions import ValidationError

from apps.core.api import PERMS
from apps.core.scoping import scope_queryset

from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.email", read_only=True, default=None)
    branch = serializers.CharField(source="branch.name", read_only=True, default=None)
    hotel = serializers.CharField(source="tenant.name", read_only=True, default=None)

    class Meta:
        model = AuditLog
        fields = ["id", "created_at", "action", "resource_type", "resource_id", "user", "branch", "hotel",
                  "ip_address", "previous_values", "new_values"]
        read_only_fields = fields


def _day(value, name):
    try:
        day = parse_date(value)
    except ValueError:
        day = None
    if day is None:
        raise ValidationError({name: "Use a date like 2026-01-31."})
    return timezone.make_aware(datetime.combine(day, time.min))


class AuditLogViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Hotel staff with audit.view see their hotel (their branch only, if tied to one); the platform sees all."""
    serializer_class = AuditLogSerializer
    permission_classes = PERMS
    permission_map = {"*": ("audit.view",)}

    def get_queryset(self):
        qs = AuditLog.objects.select_related("user", "branch", "tenant").order_by("-created_at", "pk")
        qs = scope_queryset(qs, self.request.user)
        p = self.request.query_params
        if p.get("action"):
            qs = qs.filter(action__icontains=p["action"])
        if p.get("user"):
            qs = qs.filter(user__email__icontains=p["user"])
        if p.get("resource_id"):
            qs = qs.filter(resource_id=p["resource_id"])
        if p.get("from"):
            qs = qs.filter(created_at__gte=_day(p["from"], "from"))
        if p.get("to"):
            qs = qs.filter(created_at__lt=_day(p["to"], "to") + timedelta(days=1))
        return qs
