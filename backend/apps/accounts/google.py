"""Sign in with Google (Google Identity Services ID token). The token is verified against Google's published keys.

Rules: always for one hotel; platform administrators cannot use it; staff only when the hotel turns it on and their
account is already active; accounts are linked only where Google is authoritative for the address (Gmail or a
Workspace domain), then pinned to that Google account.
"""
import jwt
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from apps.audit_logs.service import log_action
from apps.tenants.models import Tenant

from .customer_views import TERMS_VERSION
from . import cookies
from .models import User
from .security import second_factor_error

JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
_keys = None


class GoogleError(Exception):
    def __init__(self, message, code="google_failed", status=400):
        super().__init__(message)
        self.code, self.status = code, status


def _signing_key(token):
    global _keys
    _keys = _keys or jwt.PyJWKClient(JWKS_URL, cache_keys=True, timeout=10)
    return _keys.get_signing_key_from_jwt(token).key


def verify(token):
    if not settings.GOOGLE_CLIENT_ID:
        raise GoogleError("Google sign-in is not configured.")
    try:
        claims = jwt.decode(token, _signing_key(token), algorithms=["RS256"], audience=settings.GOOGLE_CLIENT_ID,
                            options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.PyJWTError as exc:
        raise GoogleError("Google sign-in could not be verified.", status=401) from exc
    email = str(claims.get("email", "")).lower()
    if claims["iss"] not in ISSUERS or not email or claims.get("email_verified") is not True:
        raise GoogleError("Google sign-in could not be verified.", status=401)
    if not (email.endswith("@gmail.com") or claims.get("hd")):
        raise GoogleError("Use your email and password for this address.", "google_not_authoritative")
    return {"sub": str(claims["sub"]), "email": email, "name": str(claims.get("name") or email.split("@")[0])[:200]}


@transaction.atomic
def sign_in(tenant, identity, *, accept_terms, request=None):
    user = User.objects.select_for_update().filter(tenant=tenant, email=identity["email"]).first()
    if tenant is None:
        # NTS Hospitality Hub itself: only a platform administrator that already exists. Google never creates one.
        if user is None or not user.is_platform_admin:
            raise GoogleError("Use your email and password for this address.", "google_not_authoritative", 403)
        if not user.is_active or user.must_change_password:
            raise GoogleError("Activate your account and set your password first.", status=403)
        if user.google_sub and user.google_sub != identity["sub"]:
            raise GoogleError("This account is linked to a different Google account.", status=403)
        if not user.google_sub:
            user.google_sub = identity["sub"]
            log_action("auth.google_linked", request=request, user=user, resource=user)
        user.last_login = timezone.now()
        user.save(update_fields=["google_sub", "last_login"])
        return user
    if user is None:
        if not accept_terms:
            raise GoogleError("Accept the Terms and Privacy Policy to create an account.", "terms_required")
        try:
            user = User.objects.create_user(
                email=identity["email"], password=None, tenant=tenant, full_name=identity["name"], is_customer=True,
                email_verified=True, google_sub=identity["sub"], terms_version=TERMS_VERSION,
                terms_accepted_at=timezone.now())
        except IntegrityError as exc:
            raise GoogleError("Please try again.") from exc
        log_action("customer.registered", request=request, user=user, tenant=tenant, resource=user,
                   new={"via": "google", "terms_version": TERMS_VERSION})
        return user
    if user.google_sub and user.google_sub != identity["sub"]:
        raise GoogleError("This account is linked to a different Google account.", status=403)
    if user.is_customer:
        if not user.is_active:
            raise GoogleError("This account is disabled.", status=403)
        if not user.email_verified:
            user.set_unusable_password()  # someone else may have registered this address and chosen the password
            user.email_verified = True
    else:
        if not user.is_active or user.must_change_password:
            raise GoogleError("Activate your account and set your password first.", status=403)
    if not user.google_sub:
        user.google_sub = identity["sub"]
        log_action("auth.google_linked", request=request, user=user, tenant=tenant, resource=user)
    user.last_login = timezone.now()
    user.save(update_fields=["google_sub", "email_verified", "password", "last_login"])
    return user


class GoogleInput(serializers.Serializer):
    credential = serializers.CharField(max_length=5000, trim_whitespace=False)
    tenant = serializers.SlugField()  # a hotel's web code, or "platform" for NTS Hospitality Hub itself
    accept_terms = serializers.BooleanField(default=False)
    otp = serializers.CharField(required=False, allow_blank=True, max_length=40, write_only=True)


class GoogleConfigView(APIView):
    """The OAuth client id is public by design; empty means Google sign-in is off."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response({"client_id": settings.GOOGLE_CLIENT_ID})


class GoogleLoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        s = GoogleInput(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        platform = d["tenant"] == "platform"
        tenant = None if platform else Tenant.objects.filter(slug=d["tenant"], status=Tenant.Status.ACTIVE).first()
        try:
            if tenant is None and not platform:
                raise GoogleError("Unknown hotel.")
            user = sign_in(tenant, verify(d["credential"]), accept_terms=d["accept_terms"], request=request)
        except GoogleError as e:
            return Response({"error": {"code": e.code, "detail": str(e)}}, status=e.status)
        from . import platform_access
        if user.is_platform_admin and not platform_access.valid(request):
            return Response({"error": {"code": "authentication_failed", "detail": "Invalid credentials."}}, status=401)
        refused = second_factor_error(user, d.get("otp"))  # Google does not replace this account's own second step
        if refused:
            return refused
        if user.is_platform_admin:
            platform_access.claim(request, user)
        refresh = RefreshToken.for_user(user)
        refresh["tenant"] = str(tenant.pk) if tenant else None
        log_action("auth.login", request=request, user=user, tenant=tenant, new={"via": "google"})
        return cookies.put(Response({"access": str(refresh.access_token), "must_change_password": False}), refresh)
