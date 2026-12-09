"""Small shared helpers for service-backed API views."""
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.reservations.services import AvailabilityConflict, BookingError

from .permissions import PasswordChangeNotPending, plan_blocks


class AnyOf(BasePermission):
    """view.permission_map = {action: (codenames...), "*": (...)}; any one is enough. Deny by default."""

    def has_permission(self, request, view):
        if request.user.is_authenticated and (blocked := plan_blocks(request.user, view)):
            self.message = blocked
            return False
        allowed = view.permission_map.get(getattr(view, "action", None), view.permission_map.get("*", ()))
        return any(request.user.has_role_permission(c) for c in allowed)


PERMS = [IsAuthenticated, PasswordChangeNotPending, AnyOf]


def valid(request, serializer_cls):
    s = serializer_cls(data=request.data, context={"request": request})
    s.is_valid(raise_exception=True)
    return s.validated_data


def error(exc):
    code = 409 if isinstance(exc, AvailabilityConflict) else 400
    return Response({"error": {"code": "conflict" if code == 409 else "invalid", "detail": str(exc)}}, status=code)


def call(serializer_cls, fn, *args, status=200, **kwargs):
    try:
        return Response(serializer_cls(fn(*args, **kwargs)).data, status=status)
    except BookingError as e:
        return error(e)


def branch_for(user, data_branch=None, obj_branch=None):
    """Object's branch, else the user's own, else the (already tenant-validated) payload value."""
    if user.tenant_id is None:
        raise PermissionDenied("Use a hotel account.")
    branch = obj_branch or user.branch or data_branch
    if branch is None:
        raise ValidationError({"branch": "This field is required."})
    if user.branch_id and branch.pk != user.branch_id:
        raise PermissionDenied("Not your branch.")
    return branch
