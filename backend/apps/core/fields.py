from rest_framework import serializers

from .scoping import scope_queryset


class TenantPrimaryKeyField(serializers.PrimaryKeyRelatedField):
    """Relation field that only accepts objects visible to the requesting user (tenant/branch scoped).
    Prevents attaching foreign-tenant objects via crafted IDs."""

    def get_queryset(self):
        request = self.context.get("request")
        qs = super().get_queryset()
        if request is None:
            return qs.none()
        return scope_queryset(qs, request.user)
