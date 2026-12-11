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
        DELETED = "deleted"  # removed from use, kept for restoring and for its money records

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
    status_reason = models.CharField(max_length=300, blank=True)  # private: never shown to the public
    status_changed_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    purged_at = models.DateTimeField(null=True, blank=True)  # personal details permanently erased; the hotel can no longer be restored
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
    size_bytes = models.PositiveBigIntegerField(default=0)  # counted against the plan's picture storage

    def save(self, *args, **kwargs):
        if self._state.adding and self.image:
            from apps.tenants.billing import check_storage
            self.size_bytes = getattr(self.image, "size", 0) or 0
            check_storage(self.tenant, self.size_bytes)
        super().save(*args, **kwargs)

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


# --- Plans and billing: what each hotel pays the platform for, and what that buys -------------------------
FEATURES = {
    "restaurant": "Restaurant and orders", "events": "Events and venues", "inventory": "Inventory and purchasing",
    "payroll": "Payroll", "hr": "Staff rota, attendance and leave", "marketing": "Marketing and promotions",
}


class Plan(BaseModel):
    class Interval(models.TextChoices):
        MONTHLY = "monthly"
        QUARTERLY = "quarterly"
        YEARLY = "yearly"

    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=40, unique=True)
    description = models.CharField(max_length=300, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="SLE", validators=[validate_currency])
    interval = models.CharField(max_length=10, choices=Interval.choices, default=Interval.MONTHLY)
    trial_days = models.PositiveIntegerField(default=14)  # 0 means no free trial
    # empty means unlimited
    max_rooms = models.PositiveIntegerField(null=True, blank=True)
    max_branches = models.PositiveIntegerField(null=True, blank=True)
    max_staff = models.PositiveIntegerField(null=True, blank=True)
    max_storage_mb = models.PositiveIntegerField(null=True, blank=True)  # pictures on the website and rooms
    annual_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)  # a monthly plan's price for paying 12 months at once
    features = models.JSONField(default=list, blank=True)  # codes from FEATURES
    is_active = models.BooleanField(default=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    def price_for(self, cycle):
        """The price for one billing cycle: the annual price when paying yearly on a monthly plan."""
        return self.annual_price if cycle == "yearly" and self.interval == "monthly" and self.annual_price is not None else self.price

    class Meta:
        ordering = ["price", "name"]

    @property
    def status(self):
        return "archived" if self.archived_at else "active" if self.is_active else "inactive"

    def __str__(self):
        return self.name


class Subscription(BaseModel):
    class Status(models.TextChoices):
        TRIALING = "trialing"
        ACTIVE = "active"
        PAST_DUE = "past_due"
        SUSPENDED = "suspended"
        EXPIRED = "expired"  # the free trial ended unpaid
        CANCELLED = "cancelled"

    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="subscription")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    period_start = models.DateField()
    period_end = models.DateField()  # the plan is paid for up to here; the next invoice is raised after it
    trial_ends_at = models.DateField(null=True, blank=True)
    price_override = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)  # a negotiated price
    agreed_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)  # the plan's price when they joined
    billing_interval = models.CharField(max_length=10, blank=True)  # "yearly" when a monthly plan is paid annually; empty follows the plan
    pending_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)  # a price rise they were told of
    pending_from = models.DateField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    next_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # a downgrade waiting for renewal
    notes = models.CharField(max_length=300, blank=True)

    @property
    def cycle(self):
        return self.billing_interval or self.plan.interval

    @property
    def price(self):
        """What this hotel pays: a negotiated price, else the price agreed when it joined, else the plan's."""
        for value in (self.price_override, self.agreed_price):
            if value is not None:
                return value
        return self.plan.price

    @property
    def locked(self):
        """Unpaid: the hotel is closed to everyone but its administrator, who can still reach billing."""
        return self.status in (self.Status.SUSPENDED, self.Status.EXPIRED)


class BillingInvoice(BaseModel):
    """What the platform bills a hotel. Numbered in order and never deleted: a mistake is voided, not erased."""

    class Status(models.TextChoices):
        DRAFT = "draft"
        SENT = "sent"
        PAID = "paid"
        VOID = "void"

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="billing_invoices")
    subscription = models.ForeignKey(Subscription, on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    sequence = models.PositiveIntegerField(unique=True)
    number = models.CharField(max_length=30, unique=True)
    description = models.CharField(max_length=300)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="SLE")
    status = models.CharField(max_length=6, choices=Status.choices, default=Status.DRAFT, db_index=True)
    issued_on = models.DateField()
    due_on = models.DateField()
    sent_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=30, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    upgrade_to = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")  # applied once this is paid

    class Meta:
        ordering = ["-sequence"]


class PlanPriceChange(BaseModel):
    """Every price a plan has had. Rows are never edited or deleted."""
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="price_changes")
    old_price = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    new_price = models.DecimalField(max_digits=12, decimal_places=2)
    old_currency = models.CharField(max_length=3, blank=True)
    new_currency = models.CharField(max_length=3)
    interval = models.CharField(max_length=10)
    effective_date = models.DateField()
    applied = models.BooleanField(default=False)  # a future-dated change waits until its date
    apply_to_existing = models.BooleanField(default=False)
    reason = models.CharField(max_length=300)
    changed_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]


class SubscriptionEvent(BaseModel):
    """What happened to a hotel's subscription: plan changes, migrations, price notices."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="subscription_events")
    kind = models.CharField(max_length=30)
    from_plan = models.CharField(max_length=100, blank=True)
    to_plan = models.CharField(max_length=100, blank=True)
    note = models.CharField(max_length=300, blank=True)
    by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]


class TrialClaim(BaseModel):
    """An email address that has had a free trial. A second hotel with the same address does not get another."""
    email = models.EmailField(unique=True)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+")


class BillingPayment(BaseModel):
    """An attempt to pay a platform invoice through the platform's own Monime account. Only Monime's own
    answer, fetched by us, makes it succeeded."""

    class Status(models.TextChoices):
        PENDING = "pending"
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    invoice = models.ForeignKey(BillingInvoice, on_delete=models.PROTECT, related_name="payments")
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40, unique=True)
    provider_session_id = models.CharField(max_length=100, blank=True, db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    checkout_url = models.URLField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at"]


class PlatformWithdrawal(BaseModel):
    """Money the platform took out of its own subscription-revenue account. Never deleted, never a hotel's money."""

    class Status(models.TextChoices):
        SENDING = "sending"
        PROCESSING = "processing"
        COMPLETED = "completed"
        FAILED = "failed"

    OPEN = ("sending", "processing")
    number = models.CharField(max_length=20, unique=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="SLE")
    provider_id = models.CharField(max_length=10)
    phone = models.CharField(max_length=20)
    financial_account_id = models.CharField(max_length=100)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SENDING)
    requested_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    idempotency_key = models.CharField(max_length=64, unique=True)
    sent_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    provider_payout_id = models.CharField(max_length=100, blank=True, db_index=True)
    failure_code = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="platform_withdrawal_gt_0"),
            models.UniqueConstraint(fields=["currency"], name="one_open_platform_withdrawal", condition=models.Q(status__in=["sending", "processing"])),
        ]

    def delete(self, *args, **kwargs):
        raise PermissionError("Withdrawal records are kept.")


class CompanyStatusHistory(BaseModel):
    """Every suspension, activation, deletion and restoration of a hotel, with who and why. Never edited."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="status_history")
    from_status = models.CharField(max_length=12)
    to_status = models.CharField(max_length=12)
    reason = models.CharField(max_length=300)
    by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]


class RecordHistory(BaseModel):
    """Every edit, deletion and restoration the platform makes to a hotel's record: what it was, what it became, who and why.
    Never edited or deleted."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="record_history")
    module = models.CharField(max_length=40, db_index=True)
    record_id = models.CharField(max_length=40, db_index=True)
    label = models.CharField(max_length=200, blank=True)
    action = models.CharField(max_length=10)  # edit, delete, restore
    previous = models.JSONField(default=dict, blank=True)
    new = models.JSONField(default=dict, blank=True)
    reason = models.CharField(max_length=300)
    by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("History is never changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("History is never deleted.")


class TenantMonime(BaseModel):
    """A hotel's own Monime space credentials, kept encrypted. Without a row the hotel uses the shared account.
    The access token and webhook secret are never shown, logged or returned once saved."""
    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="monime_credentials")
    space_id = models.CharField(max_length=100)
    token_encrypted = models.TextField()
    webhook_secret_encrypted = models.TextField()
    status = models.CharField(max_length=10, default="unchecked")  # unchecked, valid, invalid
    checked_at = models.DateTimeField(null=True, blank=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")


class StoredFile(BaseModel):
    """The size of an uploaded picture, so every picture a hotel keeps counts against its plan's storage."""
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=160, unique=True)  # model.pk.field
    size_bytes = models.PositiveBigIntegerField(default=0)
