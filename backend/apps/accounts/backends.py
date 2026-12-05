from django.contrib.auth.backends import ModelBackend

from .models import User, UserManager


class TenantEmailBackend(ModelBackend):
    """Authenticate by (email, tenant). tenant=None means platform-level accounts."""

    def authenticate(self, request, email=None, password=None, tenant=None, **kwargs):
        if not email or not password:
            return None
        try:
            user = User.objects.select_related("tenant", "branch", "role").get(
                username=UserManager.make_username(email, tenant))
        except User.DoesNotExist:
            User().set_password(password)  # equalize timing
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
