"""Platform administrators only. There is deliberately no restore endpoint: restoring is a command-line operation."""
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.audit_logs.service import log_action
from apps.core.permissions import IsPlatformAdmin, PasswordChangeNotPending
from apps.tenants.models import Tenant

from . import services, tasks
from .models import BackupRecord


class BackupSerializer(serializers.ModelSerializer):
    class Meta:
        model = BackupRecord
        fields = ["id", "scope", "tenant", "status", "storage", "key", "size", "sha256", "record_counts", "error",
                  "created_at", "completed_at", "verified_at", "verified_ok"]


class CreateInput(serializers.Serializer):
    scope = serializers.ChoiceField(choices=["platform", "tenant"], default="platform")
    tenant = serializers.UUIDField(required=False)

    def validate(self, data):
        if (data["scope"] == "tenant") != ("tenant" in data):
            raise serializers.ValidationError("Give a hotel for a hotel backup, and none for a platform backup.")
        return data


class BackupViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = BackupSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]
    queryset = BackupRecord.objects.order_by("-created_at")

    def create(self, request):
        s = CreateInput(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        tenant = get_object_or_404(Tenant, pk=d["tenant"]) if "tenant" in d else None
        record = BackupRecord.objects.create(scope=d["scope"], tenant=tenant, storage=settings.BACKUP_STORAGE,
                                             created_by=request.user)
        log_action("backup.requested", request=request, tenant=tenant, resource=record)
        transaction.on_commit(lambda: tasks.run_backup_task.delay(str(record.pk)))
        return Response(BackupSerializer(record).data, status=202)

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        record = self.get_object()
        if record.status != "completed":
            return Response({"error": {"code": "invalid", "detail": "Only completed backups can be verified."}}, status=400)
        services.verify(record)
        log_action("backup.verified", request=request, resource=record, new={"ok": record.verified_ok})
        return Response(BackupSerializer(record).data)
