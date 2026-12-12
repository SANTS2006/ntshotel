from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.utils import timezone
from drf_spectacular.utils import extend_schema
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

from . import cookies, platform_access, sessions
from .avatars import AvatarInput, avatar_url
from .avatars import replace as replace_avatar
from .models import InvitationToken, User
from .security import notify_security_change, revoke_sessions, second_factor_error


def _fail(msg="Invalid credentials.", code=status.HTTP_401_UNAUTHORIZED):
    return Response({"error": {"code": "authentication_failed", "detail": msg}}, status=code)


def _lock_key(tenant_slug, email, ip):
    return f"login-fail:{tenant_slug or 'platform'}:{email.lower()}:{ip}"


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    # hotel slug, "platform", or empty to work it out from the account
    tenant = serializers.SlugField(required=False, allow_blank=True)
    otp = serializers.CharField(required=False, allow_blank=True, max_length=40, write_only=True)  # two-step code


MAX_ACCOUNTS_PER_EMAIL = 10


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

        tenant, failed_keys = None, {key}
        if slug and slug != "platform":
            tenant = Tenant.objects.filter(slug=slug).first()
            if tenant is None:
                cache.set(key, cache.get(key, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
                return _fail()
        if slug:
            user = authenticate(request, email=email, password=password, tenant=tenant)
        else:
            # no hotel named: try this email's accounts. A guess counts against each of them, and a locked one stays shut.
            accounts = list(User.objects.filter(email=email.lower()).select_related("tenant")
                            .order_by("date_joined")[:MAX_ACCOUNTS_PER_EMAIL])
            if not accounts:
                User().set_password(password)  # equalize timing
            keys = {a.pk: _lock_key(a.tenant.slug if a.tenant_id else None, email, client_ip(request)) for a in accounts}
            failed_keys |= set(keys.values())
            matches = [found for a in accounts if cache.get(keys[a.pk], 0) < settings.LOGIN_MAX_ATTEMPTS
                       and (found := authenticate(request, email=email, password=password, tenant=a.tenant))]
            if len(matches) > 1:
                # only someone who knows the password learns where the email has accounts
                return Response({"error": {"code": "choose_hotel", "detail": "Choose which account to open.", "hotels": [
                    {"slug": m.tenant.slug, "name": m.tenant.name} if m.tenant_id
                    else {"slug": "platform", "name": "Platform administration"} for m in matches]}}, status=409)
            user = matches[0] if matches else None
            tenant = user.tenant if user else None
        if user is None:
            for each in failed_keys:
                cache.set(each, cache.get(each, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
            log_action("auth.login_failed", request=request, tenant=tenant, new={"email": email})
            return _fail()
        if user.is_platform_admin and not platform_access.valid(request):
            # not through the secret address: the same answer as a wrong password, and it counts against the guesser
            for each in failed_keys:
                cache.set(each, cache.get(each, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
            platform_access.note_miss(request)
            log_action("auth.login_failed", request=request, tenant=tenant, new={"email": email, "why": "platform sign-in without its address"})
            return _fail()
        if user.is_customer and not user.email_verified:
            return Response({"error": {"code": "email_not_verified", "detail": "Verify your email first."}}, status=403)
        if tenant and not tenant.is_operational:
            return _fail("This hotel account is not active.", status.HTTP_403_FORBIDDEN)
        locked = getattr(tenant, "subscription", None) if tenant else None
        if locked and locked.locked and (user.is_customer or not user.has_role_permission("settings.manage")):
            return _fail("This hotel's service is paused. Ask the hotel administrator.", status.HTTP_403_FORBIDDEN)
        if user.must_change_password and user.temp_password_expires_at and user.temp_password_expires_at < timezone.now():
            return _fail("Temporary password expired. Ask your administrator for a new invitation.", status.HTTP_403_FORBIDDEN)
        refused = second_factor_error(user, s.validated_data.get("otp"))
        if refused:
            if refused.data["error"]["code"] != "mfa_required":
                log_action("auth.mfa_failed", request=request, user=user, tenant=tenant)
            return refused
        cache.delete(key)
        cache.delete(_lock_key(tenant.slug if tenant else None, email, client_ip(request)))
        if user.is_platform_admin:
            platform_access.claim(request, user)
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
            owner = User.objects.filter(pk=RefreshToken(token).get("user_id")).first()
        except TokenError:
            owner = None
        if owner is not None and owner.is_platform_admin and not platform_access.valid(request):
            return _fail("Sign in again.")  # a platform session cannot be carried on without its secret address
        try:
            access, rotated = sessions.rotate(token)
        except TokenError:
            # the cookie is left alone: another request may just have replaced it with a good one
            return _fail("Invalid or expired refresh token.")
        return cookies.put(Response({"access": access}), rotated)


class PlatformAccessView(APIView):
    """The five-click door asks here for a fresh secret address. Anyone may ask (it opens nothing by itself: sign-in, role and
    second step still apply), so it is rate limited, and the answer is never logged."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "platform_access"

    @extend_schema(request=None, responses={200: dict, 404: None})
    def post(self, request):
        if not cookies.from_our_page(request):
            return Response(status=404)
        code = platform_access.issue(request)
        if code is None:
            return Response(status=404)
        response = Response({"code": code})
        response["Cache-Control"] = "no-store"
        return response


class PlatformAccessCheckView(APIView):
    """Does the address in the browser's URL still work? 204 if so, otherwise the same bare 404 as any unknown page."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(responses={204: None, 404: None})
    def get(self, request):
        if platform_access.too_many_misses(request) or not platform_access.valid(request):
            platform_access.note_miss(request)
            return Response(status=404)
        return Response(status=204)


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
                who = User.objects.filter(pk=refresh["user_id"]).first()
                if who is not None and who.is_platform_admin:
                    platform_access.revoke(request, who)  # the secret address dies with the session; the next one must be asked for afresh
                log_action("auth.logout", request=request, user=who)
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


class SwitchRoleInput(serializers.Serializer):
    role = serializers.SlugField()


class SwitchRoleView(APIView):
    """Act in another of your own roles. Permissions follow the active role, on this and every other device."""
    serializer_class = SwitchRoleInput  # for the API docs

    def post(self, request):
        s = SwitchRoleInput(data=request.data)
        s.is_valid(raise_exception=True)
        user = request.user
        role = next((r for r in user.assigned_roles() if r.code == s.validated_data["role"]), None)
        if role is None:
            return Response({"error": {"code": "not_your_role", "detail": "You do not have that role."}}, status=403)
        previous = user.role
        if role.pk != previous.pk:
            user.roles.add(previous)  # so the way back is kept for accounts that only had `role` set
            user.role = role
            user.save(update_fields=["role"])
            log_action("auth.role_switched", request=request, resource=user,
                       previous={"role": previous.code}, new={"role": role.code})
        return MeView().get(request)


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
            "id": str(u.id), "email": u.email, "full_name": u.full_name, "avatar": avatar_url(u),
            "tenant": u.tenant.slug if u.tenant_id else None,
            "branch": str(u.branch_id) if u.branch_id else None,
            "role": u.role.code if u.role_id else None,
            "role_name": u.role.name if u.role_id else None,
            "roles": [{"code": r.code, "name": r.name} for r in u.assigned_roles()],
            "permissions": sorted(u.role.permissions) if u.role_id else [],
            "is_platform_admin": u.is_platform_admin,
            "must_change_password": u.must_change_password,
            "two_step_required": u.two_step_required,
            "tenant_status": u.tenant.status if u.tenant_id else None,
            "billing_locked": bool(u.tenant_id and getattr(getattr(u.tenant, "subscription", None), "locked", False)),
        })


class AvatarView(APIView):
    """The signed-in person's own picture: POST a file as `avatar` to set it, DELETE to remove it."""

    serializer_class = AvatarInput

    def post(self, request):
        s = AvatarInput(data=request.data)
        s.is_valid(raise_exception=True)
        return replace_avatar(request, s.validated_data["avatar"]) or MeView().get(request)

    def delete(self, request):
        return replace_avatar(request) or MeView().get(request)
