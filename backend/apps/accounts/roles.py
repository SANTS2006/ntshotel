"""A hotel's roles. System roles are fixed; custom roles are created by someone who can manage roles, and can never
carry a permission that person does not hold."""
from django.utils.text import slugify
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.api import PERMS

from .models import Role
from .rbac import PERMISSIONS


class RoleSerializer(serializers.ModelSerializer):
    permissions = serializers.ListField(child=serializers.ChoiceField(choices=sorted(PERMISSIONS)), allow_empty=True)

    class Meta:
        model = Role
        fields = ["id", "code", "name", "permissions", "is_system", "require_two_step"]
        read_only_fields = ["id", "code", "is_system", "require_two_step"]

    def validate_permissions(self, value):
        user = self.context["request"].user
        added = set(value) - set(self.instance.permissions if self.instance else [])
        if any(not user.has_role_permission(p) for p in added):
            raise serializers.ValidationError("You cannot grant a permission you do not hold.")
        return sorted(set(value))


class TwoStepInput(serializers.Serializer):
    required = serializers.BooleanField()


class RoleViewSet(viewsets.ModelViewSet):
    queryset = Role.objects.none()  # types the id in the API docs; get_queryset does the scoping
    serializer_class = RoleSerializer
    permission_classes = PERMS
    permission_map = {"list": ("roles.manage", "staff.manage"), "retrieve": ("roles.manage", "staff.manage"),
                      "*": ("roles.manage",)}
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        if user.tenant_id is None:
            return Role.objects.none()
        return Role.objects.filter(tenant_id=user.tenant_id).order_by("-is_system", "name")

    def _editable(self, role=None):
        user = self.request.user
        if user.tenant_id is None or user.branch_id:
            raise PermissionDenied("Roles are managed at hotel level.")
        if role is not None:
            if role.is_system:
                raise PermissionDenied("System roles cannot be changed. Create a custom role instead.")
            if any(r.pk == role.pk for r in user.assigned_roles()):
                raise PermissionDenied("You cannot change your own role.")

    @action(detail=True, methods=["post"], url_path="two-step")
    def two_step(self, request, pk=None):
        """Applies to system roles too: this is a sign-in rule, not a change to what the role may do."""
        self._editable()
        role = self.get_object()
        s = TwoStepInput(data=request.data)
        s.is_valid(raise_exception=True)
        required = s.validated_data["required"]
        if any(not request.user.has_role_permission(p) for p in role.permissions):
            raise PermissionDenied("You cannot change a role that can do more than you can.")
        if role.require_two_step != required:
            role.require_two_step = required
            role.save(update_fields=["require_two_step", "updated_at"])
            log_action("role.two_step_changed", request=request, resource=role, new={"required": required})
        return Response(self.get_serializer(role).data)

    def perform_create(self, serializer):
        self._editable()
        tenant = self.request.user.tenant
        base = slugify(serializer.validated_data["name"])[:40] or "role"
        code, n = f"custom-{base}", 2
        while Role.objects.filter(tenant=tenant, code=code).exists():
            code, n = f"custom-{base}-{n}", n + 1
        role = serializer.save(tenant=tenant, code=code, is_system=False)
        log_action("role.created", request=self.request, resource=role, new={"permissions": role.permissions})

    def perform_update(self, serializer):
        self._editable(serializer.instance)
        previous = list(serializer.instance.permissions)
        role = serializer.save()
        log_action("role.updated", request=self.request, resource=role, previous={"permissions": previous},
                   new={"permissions": role.permissions})

    def perform_destroy(self, role):
        self._editable(role)
        if role.users.exists() or role.holders.exists():
            raise serializers.ValidationError("Move the staff using this role to another role first.")
        log_action("role.deleted", request=self.request, resource=role, previous={"permissions": role.permissions})
        role.delete()


class PermissionListView(APIView):
    permission_classes = PERMS
    permission_map = {"*": ("roles.manage",)}

    def get(self, request):
        return Response(sorted(p for p in PERMISSIONS if request.user.has_role_permission(p)))
