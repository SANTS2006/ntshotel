from django.core.validators import RegexValidator
from django.db import models

from apps.core.models import BaseModel, TenantOwnedModel
from apps.core.validators import validate_image_upload

hex_color = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Use a hex color like #1a2b3c.")
# the currencies a company may choose; SLE is the default everywhere
CURRENCIES = ["SLE", "USD", "EUR", "GBP", "NGN", "GHS", "GMD", "LRD", "GNF", "XOF", "KES", "UGX", "TZS", "ZAR"]


def validate_currency(value):
    from django.core.exceptions import ValidationError
    if value not in CURRENCIES:
        raise ValidationError(f"Choose one of: {', '.join(CURRENCIES)}.")


RESERVED_SLUGS = {"admin", "api", "platform", "www", "static", "media", "login", "hotels", "app"}


class Tenant(BaseModel):
    class Category(models.TextChoices):
        HOTEL = "hotel"
        HOSTEL = "hostel"
        RESORT = "resort"
        GUEST_HOUSE = "guest_house"
        LODGE = "lodge"
        APARTMENT = "apartment"
        OTHER = "other"

    class Status(models.TextChoices):
        ACTIVE = "active"
        SUSPENDED = "suspended"
        DEACTIVATED = "deactivated"

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=63, unique=True)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.HOTEL)
    description = models.TextField(blank=True)
    logo = models.ImageField(upload_to="tenant_logos", blank=True, validators=[validate_image_upload])
    primary_color = models.CharField(max_length=7, default="#0f4c81", validators=[hex_color])
    secondary_color = models.CharField(max_length=7, default="#f2a900", validators=[hex_color])
    country = models.CharField(max_length=100)
    city = models.CharField(max_length=100)
    address = models.CharField(max_length=300)
    currency = models.CharField(max_length=3, default="SLE", validators=[validate_currency])
    timezone = models.CharField(max_length=64, default="UTC")
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    whatsapp_number = models.CharField(max_length=30, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    # Feature switches / config (restaurant on/off, housekeeping inspection required, ...)
    settings = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return self.name

    @property
    def is_operational(self):
        return self.status == self.Status.ACTIVE


class TenantDomain(BaseModel):
    """Reserved for custom domains / subdomains (future)."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="domains")
    domain = models.CharField(max_length=253, unique=True)
    is_verified = models.BooleanField(default=False)


class Branch(TenantOwnedModel):
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=20)
    address = models.CharField(max_length=300, blank=True)
    city = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    operating_hours = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    is_main = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="uniq_branch_code_per_tenant"),
            models.UniqueConstraint(fields=["tenant"], condition=models.Q(is_main=True), name="one_main_branch_per_tenant"),
        ]

    def __str__(self):
        return f"{self.tenant.slug}:{self.code}"


class Department(TenantOwnedModel):
    name = models.CharField(max_length=100)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="uniq_department_per_tenant")]


class HotelPhoto(TenantOwnedModel):
    """A picture for the hotel's website gallery (room photos are added on the room)."""
    image = models.ImageField(upload_to="hotel-photos", validators=[validate_image_upload])
    caption = models.CharField(max_length=200, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "created_at"]


class PlatformPage(BaseModel):
    """The platform operator's own privacy policy and terms. Empty until the operator writes them."""
    class Key(models.TextChoices):
        PRIVACY = "privacy"
        TERMS = "terms"

    key = models.CharField(max_length=10, choices=Key.choices, unique=True)
    body = models.TextField(blank=True)


class SiteMessage(BaseModel):
    """A contact message or a piece of feedback sent from a public website. No hotel means the platform's own website."""

    class Kind(models.TextChoices):
        CONTACT = "contact"
        FEEDBACK = "feedback"

    class Status(models.TextChoices):
        NEW = "new"
        READ = "read"

    tenant = models.ForeignKey(Tenant, null=True, blank=True, on_delete=models.CASCADE, related_name="site_messages")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=5, choices=Status.choices, default=Status.NEW)
    name = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    message = models.TextField(blank=True)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    category = models.CharField(max_length=20, blank=True)
    consent = models.BooleanField(default=False)  # agreed that we may use the details to reply

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["tenant", "kind", "-created_at"])]
