"""Hotel onboarding: one atomic operation that provisions a tenant."""
import re
from datetime import timedelta
from html import escape

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.accounts.models import InvitationToken, Role, User
from apps.accounts.rbac import SYSTEM_ROLES
from apps.audit_logs.service import log_action
from apps.notifications.email import send_email

from .models import RESERVED_SLUGS, Branch, Department, Tenant

DEFAULT_DEPARTMENTS = ["Front Office", "Housekeeping", "Maintenance", "Food & Beverage", "Finance", "Human Resources", "Security"]


def temp_password(hotel_name, year=None):
    """First letters of each word + '@' + year, e.g. Sunrise Palace Hotel -> SPH@2026 (per product spec).
    This is only a short-lived onboarding credential: it expires and must be changed at first login."""
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z0-9]+", hotel_name)).upper() or "HT"
    return f"{initials}@{year or timezone.now().year}"


def seed_roles(tenant):
    return {code: Role.objects.create(tenant=tenant, code=code, name=name, permissions=sorted(perms), is_system=True)
            for code, (name, perms) in SYSTEM_ROLES.items()}


def validate_slug(slug):
    if slug in RESERVED_SLUGS:
        raise ValueError("This slug is reserved.")
    if Tenant.objects.filter(slug=slug).exists():
        raise ValueError("This slug is already taken.")


def create_staff_user(*, tenant, email, full_name, role, branch=None, phone="", request=None):
    """Creates a staff account with temp password + single-use invitation. Returns (user, raw_invite_token)."""
    from .billing import check_limit
    check_limit(tenant, "staff")
    pwd = temp_password(tenant.name)
    user = User.objects.create_user(
        email=email, password=pwd, tenant=tenant, branch=branch, role=role, full_name=full_name, phone=phone,
        is_active=False,  # inactive until the invitation link is redeemed
        must_change_password=True, email_verified=True,
        temp_password_expires_at=timezone.now() + timedelta(hours=settings.TEMP_PASSWORD_TTL_HOURS))
    raw = InvitationToken.issue(user, settings.INVITATION_TTL_HOURS)
    _send_invite_email(tenant, user, pwd, raw)
    return user, raw


def _send_invite_email(tenant, user, pwd, raw_token):
    base = settings.FRONTEND_URL.rstrip("/")
    site = f"{base}/hotels/{tenant.slug}"
    html = f"""
      <p>Hello {escape(user.full_name)}, an account was created for you on <b>{escape(settings.PLATFORM_NAME)}</b>.</p>
      <p>Website: <a href="{site}">{site}</a><br>Dashboard: <a href="{site}/dashboard">{site}/dashboard</a></p>
      <p>Email: <b>{escape(user.email)}</b><br>Temporary password: <b>{escape(pwd)}</b></p>
      <p><a href="{base}/activate?token={raw_token}&amp;hotel={tenant.slug}" style="display:inline-block;padding:10px 18px;background:{escape(tenant.primary_color)};color:#fff;border-radius:8px;text-decoration:none;font-weight:bold">Activate your account</a><br>
      The link expires in {settings.INVITATION_TTL_HOURS} hours and works once.</p>
      <p><b>Security:</b> you must change this password at first login. It expires in
      {settings.TEMP_PASSWORD_TTL_HOURS} hours. Never share it. Staff will never ask for it.</p>"""
    send_email(user.email, f"Your {tenant.name} account on {settings.PLATFORM_NAME}", html, sender_name=settings.PLATFORM_NAME, tenant=tenant)


@transaction.atomic
def onboard_tenant(*, data, admin_name, admin_email, admin_phone="", request=None):
    slug = data.get("slug") or slugify(data["name"])[:63]
    validate_slug(slug)
    data = {**data, "slug": slug}
    tenant = Tenant.objects.create(**data)
    branch = Branch.objects.create(tenant=tenant, name="Main Branch", code="MAIN", is_main=True,
                                   address=tenant.address, city=tenant.city)
    for name in DEFAULT_DEPARTMENTS:
        Department.objects.create(tenant=tenant, name=name)
    tenant.settings = {
        "restaurant_enabled": False, "housekeeping_inspection_required": True, "early_checkin": False,
        "check_in_time": "14:00", "check_out_time": "11:00",
        "google_staff_login": False,
    }
    tenant.save(update_fields=["settings"])
    roles = seed_roles(tenant)
    admin, _ = create_staff_user(tenant=tenant, email=admin_email, full_name=admin_name,
                                 role=roles["tenant_admin"], branch=None, phone=admin_phone)
    log_action("tenant.onboarded", request=request, tenant=tenant, resource=tenant,
               new={"slug": slug, "admin_email": admin_email})
    return tenant, admin
