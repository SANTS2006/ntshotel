"""Account self-service: password reset by email, sign out everywhere, and two-step sign-in."""
from html import escape

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.audit_logs.service import client_ip, log_action
from apps.notifications.email import send_email
from apps.tenants.models import Tenant

from . import cookies, mfa
from .models import PasswordResetToken, User

RESET_COOLDOWN_SECONDS = 60


def _error(code, detail, status=400):
    return Response({"error": {"code": code, "detail": detail}}, status=status)


def _email(user, subject, body):
    name = user.tenant.name if user.tenant_id else settings.PLATFORM_NAME
    html = f"<p>Hello {escape(user.full_name or user.email)},</p>{body}"
    send_email(user.email, f"{name}: {subject}", html, sender_name=name, tenant=user.tenant)


def notify_security_change(user, what):
    _email(user, what, f"<p>{escape(what)}. If this wasn't you, reset your password now and tell your administrator.</p>")


def revoke_sessions(user):
    """Blacklist every refresh token. Access tokens already issued last at most JWT_ACCESS_MINUTES."""
    for token in OutstandingToken.objects.filter(user=user, expires_at__gt=timezone.now()):
        BlacklistedToken.objects.get_or_create(token=token)
    if getattr(user, "is_platform_admin", False):  # a platform account's secret address goes with its sessions
        from .platform_access import revoke
        revoke(user=user, reason="sessions_revoked")


class _Public(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class ResetRequestInput(serializers.Serializer):
    email = serializers.EmailField()
    tenant = serializers.SlugField(required=False, allow_blank=True, default="")  # a hotel, "platform", or empty for all


class PasswordResetRequestView(_Public):
    def post(self, request):
        s = ResetRequestInput(data=request.data)
        s.is_valid(raise_exception=True)
        slug, email = s.validated_data["tenant"], s.validated_data["email"].lower()
        # The same answer whatever happens, so this cannot be used to find out who has an account.
        answer = Response({"detail": "If that account exists, a reset link has been emailed."}, status=202)
        key = f"reset-cooldown:{slug}:{email}"
        if cache.get(key):
            return answer
        cache.set(key, 1, RESET_COOLDOWN_SECONDS)
        if slug and slug != "platform":
            tenant = Tenant.objects.filter(slug=slug).first()
            if tenant is None or not tenant.is_operational:
                return answer
            users = User.objects.filter(tenant=tenant, email=email, is_active=True)
        else:
            users = User.objects.filter(email=email, is_active=True)
            if slug == "platform":
                users = users.filter(tenant=None, is_platform_admin=True)
        # no hotel named: one link per account with this email; each message names its hotel
        for user in users.select_related("tenant").order_by("date_joined")[:10]:
            _send_reset(request, user)
        return answer


def _send_reset(request, user):
    if user.tenant_id is None:
        if not user.is_platform_admin:
            return
    elif not user.tenant.is_operational:
        return
    if user.must_change_password and user.temp_password_expires_at and user.temp_password_expires_at < timezone.now():
        return  # an expired invitation is renewed by an administrator, not by a reset
    raw = PasswordResetToken.issue(user, settings.PASSWORD_RESET_TTL_MINUTES)
    link = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?token={raw}"
    if user.tenant_id:
        link += f"&hotel={user.tenant.slug}"
    _email(user, "reset your password",
           f'<p><a href="{escape(link)}">Choose a new password</a></p>'
           f"<p>The link works once and expires in {settings.PASSWORD_RESET_TTL_MINUTES} minutes. "
           f"If you didn't ask for it, ignore this email: your password has not changed.</p>")
    log_action("auth.password_reset_requested", request=request, user=user, tenant=user.tenant)


class ResetConfirmInput(serializers.Serializer):
    token = serializers.CharField(max_length=200)
    new_password = serializers.CharField(trim_whitespace=False, write_only=True)


class PasswordResetConfirmView(_Public):
    def post(self, request):
        s = ResetConfirmInput(data=request.data)
        s.is_valid(raise_exception=True)
        invalid = _error("invalid_token", "Invalid, used or expired link.")
        user = PasswordResetToken.peek(s.validated_data["token"])
        if user is None or not user.is_active:
            return invalid
        password = s.validated_data["new_password"]
        try:
            validate_password(password, user)  # before using up the link, so a weak password can be retried
        except DjangoValidationError as e:
            return _error("invalid", {"new_password": list(e.messages)})
        with transaction.atomic():
            if not PasswordResetToken.consume(s.validated_data["token"]):
                return invalid
            user.set_password(password)
            user.must_change_password = False
            user.temp_password_expires_at = None
            user.email_verified = True  # they received the link
            user.save(update_fields=["password", "must_change_password", "temp_password_expires_at", "email_verified"])
            revoke_sessions(user)
        cache.delete(f"login-fail:{user.tenant.slug if user.tenant_id else 'platform'}:{user.email}:{client_ip(request)}")
        log_action("auth.password_reset", request=request, user=user, tenant=user.tenant)
        notify_security_change(user, "Your password was reset")
        return Response({"detail": "Password changed. You can now sign in."})


class LogoutAllView(APIView):
    allow_password_change_pending = True
    allow_two_step_pending = True

    def post(self, request):
        revoke_sessions(request.user)
        log_action("auth.logout_all", request=request)
        return cookies.drop(Response(
            {"detail": f"Signed out. Other devices lose access within {settings.JWT_ACCESS_MINUTES} minutes."}))


class PasswordInput(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False, write_only=True)


class CodeInput(serializers.Serializer):
    code = serializers.CharField(max_length=40)


class DisableInput(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False, write_only=True)
    code = serializers.CharField(max_length=40)


class _SignedIn(APIView):
    allow_two_step_pending = True
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def data(self, serializer):
        s = serializer(data=self.request.data)
        s.is_valid(raise_exception=True)
        return s.validated_data


class MfaSetupView(_SignedIn):
    """Step one: a new secret to add to the authenticator app. Nothing changes until a code from it is confirmed."""

    def post(self, request):
        d = self.data(PasswordInput)
        user = request.user
        if user.mfa_enabled:
            return _error("mfa_enabled", "Two-step sign-in is already on.")
        if not user.check_password(d["password"]):
            return _error("invalid", {"password": ["Incorrect password."]})
        secret = mfa.new_secret()
        user.mfa_secret, user.mfa_last_step = mfa.encrypt(secret), 0
        user.save(update_fields=["mfa_secret", "mfa_last_step"])
        uri = mfa.provisioning_uri(secret, user)
        return Response({"secret": secret, "uri": uri, "qr_svg": mfa.qr_svg(uri)}, headers={"Cache-Control": "no-store"})


class MfaEnableView(_SignedIn):
    def post(self, request):
        d = self.data(CodeInput)
        user = request.user
        if user.mfa_enabled:
            return _error("mfa_enabled", "Two-step sign-in is already on.")
        if not user.mfa_secret:
            return _error("mfa_not_started", "Start the setup first.")
        try:
            if len(d["code"].replace(" ", "")) != 6 or not mfa.consume(user, d["code"]):
                return _error("invalid", {"code": ["That code is not right."]})
        except mfa.TooManyAttempts:
            return _error("throttled", "Too many wrong codes. Try again later.", 429)
        codes, user.mfa_recovery = mfa.new_recovery_codes(user)
        user.mfa_enabled = True
        user.save(update_fields=["mfa_enabled", "mfa_recovery"])
        log_action("auth.mfa_enabled", request=request)
        notify_security_change(user, "Two-step sign-in was turned on")
        return Response({"recovery_codes": codes}, headers={"Cache-Control": "no-store"})


class MfaDisableView(_SignedIn):
    def post(self, request):
        d = self.data(DisableInput)
        user = request.user
        if not user.mfa_enabled:
            return _error("mfa_disabled", "Two-step sign-in is not on.")
        if user.two_step_required:
            return _error("mfa_required_by_role", "Your role requires two-step sign-in, so it cannot be turned off.", 403)
        if not user.check_password(d["password"]):
            return _error("invalid", {"password": ["Incorrect password."]})
        try:
            if not mfa.consume(user, d["code"]):
                return _error("invalid", {"code": ["That code is not right."]})
        except mfa.TooManyAttempts:
            return _error("throttled", "Too many wrong codes. Try again later.", 429)
        mfa.clear(user)
        log_action("auth.mfa_disabled", request=request)
        notify_security_change(user, "Two-step sign-in was turned off")
        return Response({"detail": "Two-step sign-in is off."})


def second_factor_error(user, otp):
    """None when the sign-in may continue, otherwise the response to send."""
    if not user.mfa_enabled:
        return None
    if not str(otp or "").strip():
        return _error("mfa_required", "Enter the code from your authenticator app.", 401)
    try:
        if mfa.consume(user, otp):
            return None
    except mfa.TooManyAttempts:
        return _error("throttled", "Too many wrong codes. Try again later.", 429)
    return _error("mfa_invalid", "That code is not right.", 401)
