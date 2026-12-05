from django.db import models

from apps.core.models import BaseModel


class BackupRecord(BaseModel):
    class Status(models.TextChoices):
        RUNNING = "running"
        COMPLETED = "completed"
        FAILED = "failed"
        PURGED = "purged"  # removed by the retention policy

    tenant = models.ForeignKey("tenants.Tenant", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    scope = models.CharField(max_length=8, choices=[("platform", "Platform"), ("tenant", "Tenant")])
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    storage = models.CharField(max_length=5)
    key = models.CharField(max_length=200, blank=True)
    size = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    record_counts = models.JSONField(default=dict)
    error = models.CharField(max_length=300, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_ok = models.BooleanField(null=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
