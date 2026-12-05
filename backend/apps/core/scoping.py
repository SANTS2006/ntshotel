"""Tenant / branch scoping. The only supported way for views to touch tenant data."""
from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied


def scope_queryset(qs, user):
    """Restrict a queryset to the user's tenant (and branch, if the user is branch-bound)."""
    model = qs.model
    if not user.is_authenticated:  # also what the API schema generator sees
        return qs.none()
    if user.is_platform_admin:
        return qs
    if user.tenant_id is None:
        return qs.none()
    field_names = {f.name for f in model._meta.get_fields()}
    if model._meta.label == "tenants.Tenant":
        return qs.filter(pk=user.tenant_id)
    if "tenant" not in field_names:
        raise RuntimeError(f"{model.__name__} is not tenant-owned; refusing to scope implicitly.")
    qs = qs.filter(tenant_id=user.tenant_id)
    if user.branch_id and "branch" in field_names:
        qs = qs.filter(branch_id=user.branch_id)
    elif user.branch_id and model._meta.label == "tenants.Branch":
        qs = qs.filter(pk=user.branch_id)
    return qs


class TenantScopedViewSet(viewsets.ModelViewSet):
    """
    - Queryset always filtered by the authenticated user's tenant/branch (foreign objects -> 404).
    - `tenant` (and `branch` for branch-bound users) are injected server-side on create;
      serializers must not expose them as writable.
    """
    base_queryset = None  # set on subclass: Model.objects.all()

    def get_queryset(self):
        return scope_queryset(self.base_queryset.all(), self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        if user.is_platform_admin and user.tenant_id is None:
            raise PermissionDenied("Platform admins must use the tenant-specific admin endpoints to create tenant data.")
        extra = {"tenant": user.tenant}
        if user.branch_id and "branch" in {f.name for f in serializer.Meta.model._meta.get_fields()}:
            extra["branch"] = user.branch
        serializer.save(**extra)
