import uuid

from django.db import models


class BaseModel(models.Model):
    """UUID primary key (safe to expose) + timestamps."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantOwnedModel(BaseModel):
    """Every tenant-owned record carries a non-null tenant FK."""
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True


class BranchOwnedModel(TenantOwnedModel):
    """Branch-owned record. Branch must belong to the same tenant (validated in services/serializers)."""
    branch = models.ForeignKey("tenants.Branch", on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True
