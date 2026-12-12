import hashlib
import secrets
import string
import uuid
from datetime import timedelta

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import BaseModel
from apps.core.validators import validate_image_upload


class Role(BaseModel):
    """Per-tenant role = named bundle of permission codenames. System roles are seeded; custom roles allowed."""
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.CASCADE, related_name="roles")
    code = models.SlugField(max_length=50)
    name = models.CharField(max_length=100)
    permissions = models.JSONField(default=list)
    require_two_step = models.BooleanField(default=False)  # holders must set it up before doing anything else
    is_system = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="uniq_role_code_per_tenant")]

    def __str__(self):
        return f"{self.tenant_id}:{self.code}"


class UserManager(BaseUserManager):
    use_in_migrations = True

    @staticmethod
    def make_username(email, tenant):
        return f"{tenant.pk if tenant else 'platform'}:{email.strip().lower()}"

    def create_user(self, email, password=None, tenant=None, **extra):
        email = email.strip().lower()
        user = self.model(email=email, tenant=tenant, username=self.make_username(email, tenant), **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password, **extra):
        extra.setdefault("is_platform_admin", True)
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("email_verified", True)
        return self.create_user(email, password, tenant=None, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """
    Identity is (tenant, email): the same email may be a customer at several hotels.
    `username` is the derived unique key "<tenant_id|platform>:<email>".
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=300, unique=True, editable=False)
    email = models.EmailField()
    tenant = models.ForeignKey("tenants.Tenant", null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    branch = models.ForeignKey("tenants.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    role = models.ForeignKey(Role, null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    # every role this person may act in; `role` is the one they are acting in now, and the only one that grants anything
    roles = models.ManyToManyField(Role, blank=True, related_name="holders")
    full_name = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    avatar = models.ImageField(upload_to="avatars", blank=True, validators=[validate_image_upload])
    # {category: [channels]} chosen for copies outside the app; see apps/notifications/preferences.py
    notification_prefs = models.JSONField(default=dict, blank=True)
    verified_phone = models.CharField(max_length=16, blank=True)  # the number a texted code confirmed

    is_platform_admin = models.BooleanField(default=False)
    # what a platform staff member may do: super (everything), admin (not money out), finance (billing and money), support (read only)
    platform_role = models.CharField(max_length=10, default="super", choices=[("super", "Super administrator"), ("admin", "Platform administrator"), ("finance", "Finance administrator"), ("support", "Support administrator")])
    is_customer = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)  # Django admin access only
    email_verified = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=False)
    temp_password_expires_at = models.DateTimeField(null=True, blank=True)
    terms_version = models.CharField(max_length=20, blank=True)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    date_joined = models.DateTimeField(default=timezone.now)
    google_sub = models.CharField(max_length=64, blank=True)  # set once linked to a Google account
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret = models.CharField(max_length=300, blank=True)  # encrypted, see mfa.py
    mfa_recovery = models.JSONField(default=list, blank=True)  # hashes of unused recovery codes
    mfa_last_step = models.BigIntegerField(default=0)  # stops an authenticator code being used twice

    objects = UserManager()
    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(is_platform_admin=False) | models.Q(tenant__isnull=True),
                name="platform_admin_has_no_tenant"),
            models.CheckConstraint(
                condition=models.Q(branch__isnull=True) | models.Q(tenant__isnull=False),
                name="branch_requires_tenant"),
        ]
        indexes = [models.Index(fields=["tenant", "email"])]

    def __str__(self):
        return self.email

    @property
    def two_step_required(self):
        if self.is_platform_admin:
            return settings.REQUIRE_PLATFORM_ADMIN_TWO_STEP
        # any role they can switch into counts, so a quieter role cannot be used to skip the rule
        return bool(self.role_id and (self.role.require_two_step or self.roles.filter(require_two_step=True).exists()))

    def assigned_roles(self):
        """Every role this person can switch between, the active one included."""
        listed = list(self.roles.all())
        if self.role_id and all(r.pk != self.role_id for r in listed):
            listed.append(self.role)  # accounts that only ever had one role
        return sorted(listed, key=lambda r: r.name)

    def has_role_permission(self, codename):
        if self.is_platform_admin:
            return True
        return bool(self.role_id and codename in (self.role.permissions or []))


def _hash(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


class InvitationToken(BaseModel):
    """Single-use, expiring account-activation token. Only a hash is stored."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="invitations")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, user, ttl_hours):
        raw = secrets.token_urlsafe(32)
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())  # invalidate older
        cls.objects.create(user=user, token_hash=_hash(raw), expires_at=timezone.now() + timedelta(hours=ttl_hours))
        return raw

    @classmethod
    def redeem(cls, raw):
        """Atomically consume a valid token and return its user, else None."""
        h = _hash(raw)
        updated = cls.objects.filter(token_hash=h, used_at__isnull=True, expires_at__gt=timezone.now()) \
            .update(used_at=timezone.now())
        if not updated:
            return None
        return cls.objects.select_related("user").get(token_hash=h).user


class PasswordResetToken(BaseModel):
    """Single-use, expiring password-reset link. Only a hash is stored."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="password_resets")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, user, ttl_minutes):
        raw = secrets.token_urlsafe(32)
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())  # only the newest works
        cls.objects.create(user=user, token_hash=_hash(raw), expires_at=timezone.now() + timedelta(minutes=ttl_minutes))
        return raw

    @classmethod
    def _live(cls, raw):
        return cls.objects.filter(token_hash=_hash(raw), used_at__isnull=True, expires_at__gt=timezone.now())

    @classmethod
    def peek(cls, raw):
        """The user a token belongs to, without using it up."""
        token = cls._live(raw).select_related("user", "user__tenant").first()
        return token.user if token else None

    @classmethod
    def consume(cls, raw):
        return bool(cls._live(raw).update(used_at=timezone.now()))


class EmailVerificationCode(BaseModel):
    """Six-character alphanumeric code; hashed, expiring, attempt-limited, single-use."""
    ALPHABET = string.ascii_uppercase + string.digits
    MAX_ATTEMPTS = 5
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="verification_codes")
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, user, ttl_minutes=10):
        raw = "".join(secrets.choice(cls.ALPHABET) for _ in range(6))
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        cls.objects.create(user=user, code_hash=_hash(raw + str(user.pk)),
                           expires_at=timezone.now() + timedelta(minutes=ttl_minutes))
        return raw

    @classmethod
    def verify(cls, user, raw):
        with transaction.atomic():
            obj = cls.objects.select_for_update().filter(user=user, used_at__isnull=True).order_by("-created_at").first()
            if not obj or obj.expires_at <= timezone.now() or obj.attempts >= cls.MAX_ATTEMPTS:
                return False
            if secrets.compare_digest(obj.code_hash, _hash(raw.strip().upper() + str(user.pk))):
                obj.used_at = timezone.now()
                obj.save(update_fields=["used_at"])
                return True
            obj.attempts += 1
            obj.save(update_fields=["attempts"])
            return False


class PlatformAccessSecret(models.Model):
    """One secret address for the platform admin area. Only a keyed hash is kept: the secret itself is shown once, to the
    browser that asked for it, and can never be read back. It is valid only until it expires or is revoked."""
    digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    claimed_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")  # who signed in with it
    claimed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=30, blank=True)  # logout, replaced, expired
    requested_from = models.CharField(max_length=64, blank=True)  # a hash of the requester's address, never the address

    class Meta:
        indexes = [models.Index(fields=["expires_at"])]
