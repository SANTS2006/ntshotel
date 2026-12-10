from rest_framework.permissions import BasePermission


def plan_blocks(user, view):
    """Why the hotel's plan rules this screen out, or None."""
    from apps.tenants.billing import feature_blocked
    return feature_blocked(user, view)


class PasswordChangeNotPending(BasePermission):
    """Blocks all endpoints for users who must change their password, except views that opt in."""
    message = "Password change required before continuing."

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return True  # authentication is enforced by IsAuthenticated
        if getattr(user, "must_change_password", False):
            return bool(getattr(view, "allow_password_change_pending", False))
        if getattr(user, "two_step_required", False) and not user.mfa_enabled and not getattr(view, "allow_two_step_pending", False):
            self.message = "Set up two-step sign-in before continuing."
            return False
        return True


class IsPlatformAdmin(BasePermission):
    """Platform staff only, and only as far as their platform role goes. Support reads; finance writes billing and money;
    admin writes everything except taking money out; super does all. Views opt in with finance_write / finance_only."""

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated and u.is_platform_admin):
            return False
        role = getattr(u, "platform_role", "super")
        if role == "super" or request.method in ("GET", "HEAD", "OPTIONS"):
            return True
        if getattr(view, "finance_only", False):
            return False
        if role == "finance":
            return bool(getattr(view, "finance_write", False))
        return role == "admin"


class HasTenantPermission(BasePermission):
    """
    Backend RBAC: the view declares `required_permission = "rooms.manage"` (or a dict by action).
    Platform admins pass; tenant users need the codename on their role.
    """

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated):
            return False
        if u.is_platform_admin:
            return True
        if (blocked := plan_blocks(u, view)):
            self.message = blocked
            return False
        required = getattr(view, "required_permission", None)
        if isinstance(required, dict):
            required = required.get(getattr(view, "action", None)) or required.get("*")
        if required is None:
            return False  # deny by default
        return u.has_role_permission(required)
