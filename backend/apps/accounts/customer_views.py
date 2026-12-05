"""Customer (guest) accounts: registration with terms acceptance, email verification codes, resend with cooldown."""
from html import escape

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.audit_logs.service import client_ip, log_action
from apps.notifications.email import send_email
from apps.tenants.models import Tenant

from .models import EmailVerificationCode, User

TERMS_VERSION = "2026-01"
RESEND_COOLDOWN_SECONDS = 60
VERIFY_MAX_PER_HOUR = 20


def send_verification_email(tenant, user):
    code = EmailVerificationCode.issue(user)
    html = (f'<div style="font-family:Arial,sans-serif;max-width:520px;margin:auto">'
            f'<h2 style="color:{escape(tenant.primary_color)}">{escape(tenant.name)}</h2>'
            f"<p>Hello {escape(user.full_name)}, your verification code is:</p>"
            f'<p style="font-size:28px;letter-spacing:6px"><b>{code}</b></p>'
            f"<p>It expires in 10 minutes and can be used once. If you didn't register, ignore this email.</p></div>")
    send_email(user.email, f"{tenant.name}: your verification code", html, sender_name=tenant.name)


def _active_tenant(slug):
    return get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    full_name = serializers.CharField(max_length=200)
    phone = serializers.RegexField(r"^\+?[0-9 ()-]{6,20}$", required=False, allow_blank=True)
    accept_terms = serializers.BooleanField()

    def validate_accept_terms(self, v):
        if v is not True:
            raise serializers.ValidationError("You must accept the Terms and Conditions and Privacy Policy.")
        return v


class CustomerRegisterView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request, slug):
        tenant = _active_tenant(slug)
        s = RegisterSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            validate_password(d["password"])
        except DjangoValidationError as e:
            return Response({"error": {"code": "invalid", "detail": {"password": list(e.messages)}}}, status=400)
        email = d["email"].lower()
        # Same response whether or not the email exists, to avoid account enumeration.
        generic = Response({"detail": "If this email can be registered, a verification code has been sent."}, status=202)
        if User.objects.filter(tenant=tenant, email=email).exists():
            return generic
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    email=email, password=d["password"], tenant=tenant, full_name=d["full_name"],
                    phone=d.get("phone", ""), is_customer=True, email_verified=False,
                    terms_version=TERMS_VERSION, terms_accepted_at=timezone.now())
        except IntegrityError:
            return generic
        send_verification_email(tenant, user)
        log_action("customer.registered", request=request, user=user, tenant=tenant, resource=user,
                   new={"terms_version": TERMS_VERSION})
        return generic


class VerifyEmailView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        slug, email, code = (str(request.data.get(k, "")) for k in ("tenant", "email", "code"))
        tenant = Tenant.objects.filter(slug=slug).first()
        user = User.objects.filter(tenant=tenant, email=email.lower(), is_customer=True).first() if tenant else None
        bad = Response({"error": {"code": "invalid_code", "detail": "Invalid or expired code."}}, status=400)
        key = f"verify-hourly:{getattr(user, 'pk', email)}:{client_ip(request)}"
        if cache.get(key, 0) >= VERIFY_MAX_PER_HOUR:
            return Response({"error": {"code": "throttled", "detail": "Too many attempts."}}, status=429)
        cache.set(key, cache.get(key, 0) + 1, 3600)
        if user is None or not EmailVerificationCode.verify(user, code):
            return bad
        user.email_verified = True
        user.save(update_fields=["email_verified"])
        log_action("customer.email_verified", request=request, user=user, tenant=tenant)
        return Response({"detail": "Email verified. You can now log in."})


class ResendCodeView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        slug, email = str(request.data.get("tenant", "")), str(request.data.get("email", "")).lower()
        tenant = Tenant.objects.filter(slug=slug, status=Tenant.Status.ACTIVE).first()
        generic = Response({"detail": "If the account exists and is unverified, a new code was sent."}, status=202)
        if not tenant:
            return generic
        key = f"resend-cooldown:{slug}:{email}"
        if cache.get(key):
            return Response({"error": {"code": "cooldown", "detail": f"Wait {RESEND_COOLDOWN_SECONDS}s before requesting another code."}}, status=429)
        user = User.objects.filter(tenant=tenant, email=email, is_customer=True, email_verified=False).first()
        cache.set(key, 1, RESEND_COOLDOWN_SECONDS)
        if user:
            send_verification_email(tenant, user)
        return generic
