from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from apps.audit_logs.service import client_ip, log_action
from apps.core.permissions import PasswordChangeNotPending
from apps.tenants.models import Tenant

from . import cookies, sessions
from .models import InvitationToken, User
from .security import notify_security_change, revoke_sessions, second_factor_error


def _fail(msg="Invalid credentials.", code=status.HTTP_401_UNAUTHORIZED):
    return Response({"error": {"code": "authentication_failed", "detail": msg}}, status=code)


def _lock_key(tenant_slug, email, ip):
    return f"login-fail:{tenant_slug or 'platform'}:{email.lower()}:{ip}"


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    tenant = serializers.SlugField(required=False, allow_blank=True)  # hotel slug; empty = platform login
    otp = serializers.CharField(required=False, allow_blank=True, max_length=40, write_only=True)  # two-step code


class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        s = LoginSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        email, password, slug = s.validated_data["email"], s.validated_data["password"], s.validated_data.get("tenant") or None
        key = _lock_key(slug, email, client_ip(request))
        if cache.get(key, 0) >= settings.LOGIN_MAX_ATTEMPTS:
            return _fail("Too many failed attempts. Try again later.", status.HTTP_429_TOO_MANY_REQUESTS)

        tenant = None
        if slug:
            tenant = Tenant.objects.filter(slug=slug).first()
            if tenant is None:
                cache.set(key, cache.get(key, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
                return _fail()
        user = authenticate(request, email=email, password=password, tenant=tenant)
        if user is None:
            cache.set(key, cache.get(key, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
            log_action("auth.login_failed", request=request, tenant=tenant, new={"email": email})
            return _fail()
        if user.is_customer and not user.email_verified:
            return Response({"error": {"code": "email_not_verified", "detail": "Verify your email first."}}, status=403)
        if tenant and not tenant.is_operational:
            return _fail("This hotel account is not active.", status.HTTP_403_FORBIDDEN)
        if user.must_change_password and user.temp_password_expires_at and user.temp_password_expires_at < timezone.now():
            return _fail("Temporary password expired. Ask your administrator for a new invitation.", status.HTTP_403_FORBIDDEN)
        refused = second_factor_error(user, s.validated_data.get("otp"))
        if refused:
            if refused.data["error"]["code"] != "mfa_required":
                log_action("auth.mfa_failed", request=request, user=user, tenant=tenant)
            return refused
        cache.delete(key)
        refresh = RefreshToken.for_user(user)
        refresh["tenant"] = str(user.tenant_id) if user.tenant_id else None
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        log_action("auth.login", request=request, user=user, tenant=tenant)
        return cookies.put(Response({"access": str(refresh.access_token),
                                     "must_change_password": user.must_change_password}), refresh)


class RefreshView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    # its own limit: every page load refreshes, and everyone at one hotel may share an address
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "refresh"

    def post(self, request):
        token = cookies.read(request)
        if not (token and cookies.from_our_page(request)):
            return _fail("Sign in again.")
        try:
            access, rotated = sessions.rotate(token)
        except TokenError:
            # the cookie is left alone: another request may just have replaced it with a good one
            return _fail("Invalid or expired refresh token.")
        return cookies.put(Response({"access": access}), rotated)


class LogoutView(APIView):
    """Works from the cookie alone, so signing out still succeeds after the access token has expired."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        token = cookies.read(request)
        if not cookies.from_our_page(request):
            return _fail("Sign in again.")
        if token:
            try:
                refresh = RefreshToken(token)
                refresh.blacklist()
                log_action("auth.logout", request=request, user=User.objects.filter(pk=refresh["user_id"]).first())
            except TokenError:
                pass
        return cookies.drop(Response(status=status.HTTP_204_NO_CONTENT))


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(trim_whitespace=False)


class ChangePasswordView(APIView):
    allow_password_change_pending = True
    allow_two_step_pending = True

    def post(self, request):
        s = ChangePasswordSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = request.user
        if not user.check_password(s.validated_data["old_password"]):
            return Response({"error": {"code": "invalid", "detail": {"old_password": ["Incorrect password."]}}}, status=400)
        try:
            validate_password(s.validated_data["new_password"], user)
        except Exception as e:
            return Response({"error": {"code": "invalid", "detail": {"new_password": list(getattr(e, "messages", [str(e)]))}}}, status=400)
        if user.check_password(s.validated_data["new_password"]):
            return Response({"error": {"code": "invalid", "detail": {"new_password": ["Choose a different password."]}}}, status=400)
        user.set_password(s.validated_data["new_password"])
        user.must_change_password = False
        user.temp_password_expires_at = None
        user.save(update_fields=["password", "must_change_password", "temp_password_expires_at"])
        revoke_sessions(user)
        log_action("auth.password_changed", request=request, user=user)
        notify_security_change(user, "Your password was changed")
        return cookies.drop(Response({"detail": "Password changed. Please log in again."}))


class ActivateView(APIView):
    """Redeems a single-use invitation token. Activation does not log the user in."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        user = InvitationToken.redeem(str(request.data.get("token", "")))
        if user is None:
            return Response({"error": {"code": "invalid_token", "detail": "Invalid, used or expired link."}}, status=400)
        user.is_active = True
        user.save(update_fields=["is_active"])
        log_action("auth.account_activated", request=request, user=user, tenant=user.tenant)
        return Response({"detail": "Account activated. Log in with your temporary password."})


class ProfileInput(serializers.Serializer):
    full_name = serializers.CharField(required=False, max_length=200)
    phone = serializers.RegexField(r"^\+?[0-9 ()-]{6,20}$", required=False, allow_blank=True)


class MeView(APIView):
    allow_password_change_pending = True
    allow_two_step_pending = True

    def patch(self, request):
        if request.user.must_change_password:
            return Response({"error": {"code": "password_change_required", "detail": "Change your password first."}}, status=403)
        s = ProfileInput(data=request.data)
        s.is_valid(raise_exception=True)
        if s.validated_data:
            for name, value in s.validated_data.items():
                setattr(request.user, name, value)
            request.user.save(update_fields=list(s.validated_data))
            log_action("auth.profile_updated", request=request, resource=request.user, new=s.validated_data)
        return self.get(request)

    def get(self, request):
        u = request.user
        return Response({
            "phone": u.phone, "mfa_enabled": u.mfa_enabled,
            "id": str(u.id), "email": u.email, "full_name": u.full_name,
            "tenant": u.tenant.slug if u.tenant_id else None,
            "branch": str(u.branch_id) if u.branch_id else None,
            "role": u.role.code if u.role_id else None,
            "permissions": sorted(u.role.permissions) if u.role_id else [],
            "is_platform_admin": u.is_platform_admin,
            "must_change_password": u.must_change_password,
            "two_step_required": u.two_step_required,
        })
