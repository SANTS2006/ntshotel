from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import BaseModel, BranchOwnedModel, TenantOwnedModel

STARS = {"validators": [MinValueValidator(1), MaxValueValidator(5)]}


class Promotion(TenantOwnedModel):
    class Kind(models.TextChoices):
        PERCENT = "percent"
        FIXED = "fixed"

    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    code = models.CharField(max_length=30)  # stored upper-case
    kind = models.CharField(max_length=7, choices=Kind.choices)
    value = models.DecimalField(max_digits=12, decimal_places=2)
    valid_from = models.DateField()  # window in which the booking may be made
    valid_to = models.DateField()
    min_nights = models.PositiveSmallIntegerField(default=1)
    min_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    categories = models.ManyToManyField("rooms.RoomCategory", blank=True, related_name="+")  # empty = all
    usage_limit = models.PositiveIntegerField(null=True, blank=True)
    show_on_website = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="uniq_promo_code_per_tenant"),
            models.CheckConstraint(condition=models.Q(value__gt=0), name="promo_value_gt_0"),
            models.CheckConstraint(condition=models.Q(valid_to__gte=models.F("valid_from")), name="promo_window"),
        ]


class Review(BranchOwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"

    reservation = models.OneToOneField("reservations.Reservation", on_delete=models.PROTECT, related_name="review")
    author = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    overall = models.PositiveSmallIntegerField(**STARS)
    cleanliness = models.PositiveSmallIntegerField(**STARS)
    staff = models.PositiveSmallIntegerField(**STARS)
    facilities = models.PositiveSmallIntegerField(**STARS)
    location = models.PositiveSmallIntegerField(**STARS)
    text = models.TextField(blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    response = models.TextField(blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    report_count = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=["tenant", "status", "-created_at"])]


class RateRule(TenantOwnedModel):
    """A nightly price change: a season or holiday (date range) and/or particular weekdays.
    Rules do not stack: for each night the matching rule with the highest priority wins."""
    class Kind(models.TextChoices):
        SEASON = "season"
        WEEKEND = "weekend"
        HOLIDAY = "holiday"
        LONG_STAY = "long_stay"
        OCCUPANCY = "occupancy"

    class Adjustment(models.TextChoices):
        PRICE = "price"      # the nightly price becomes `value`
        PERCENT = "percent"  # base price changed by `value` percent (negative = cheaper)
        AMOUNT = "amount"    # base price changed by `value`

    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.SEASON)
    category = models.ForeignKey("rooms.RoomCategory", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)  # inclusive
    weekdays = models.JSONField(default=list, blank=True)  # 0=Monday .. 6=Sunday; empty = every day
    min_nights = models.PositiveSmallIntegerField(default=1)  # applies only to stays at least this long
    # applies on nights when the room category is already this full (at the room's branch)
    min_occupancy_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    adjustment = models.CharField(max_length=7, choices=Adjustment.choices)
    value = models.DecimalField(max_digits=12, decimal_places=2)
    priority = models.SmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)


class CorporateAccount(TenantOwnedModel):
    """A company with a negotiated room discount. Chosen by staff at booking; never selectable by the public."""
    name = models.CharField(max_length=150)
    contact_name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2)
    is_active = models.BooleanField(default=True)
    address = models.CharField(max_length=300, blank=True)  # printed on invoices
    tax_number = models.CharField(max_length=50, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_corporate_name_per_tenant"),
            models.CheckConstraint(condition=models.Q(discount_percent__gte=0, discount_percent__lte=100),
                                   name="corporate_discount_valid"),
        ]


class Package(TenantOwnedModel):
    """A bundle sold with a stay: a room discount and/or extras for one price per stay."""
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    categories = models.ManyToManyField("rooms.RoomCategory", blank=True, related_name="+")  # empty = all
    min_nights = models.PositiveSmallIntegerField(default=1)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)  # charged once per stay
    room_discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    show_on_website = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_package_name_per_tenant"),
            models.CheckConstraint(condition=models.Q(price__gte=0, room_discount_percent__gte=0,
                                                      room_discount_percent__lte=100), name="package_values_valid"),
        ]


class PackageItem(BaseModel):
    package = models.ForeignKey(Package, on_delete=models.CASCADE, related_name="items")
    service = models.ForeignKey("operations.Service", on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveSmallIntegerField(default=1)
