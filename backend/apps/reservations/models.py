from datetime import timedelta
from decimal import Decimal

from django.db import models

from apps.core.models import BaseModel, BranchOwnedModel, TenantOwnedModel


class Guest(BranchOwnedModel):
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="guest_profiles")
    full_name = models.CharField(max_length=200)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    nationality = models.CharField(max_length=100, blank=True)
    id_type = models.CharField(max_length=30, blank=True)
    id_number = models.CharField(max_length=60, blank=True)
    address = models.CharField(max_length=300, blank=True)
    emergency_contact = models.CharField(max_length=200, blank=True)
    preferences = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    is_vip = models.BooleanField(default=False)
    anonymised_at = models.DateTimeField(null=True, blank=True)  # personal details removed; see guestcare/privacy.py

    class Meta:
        indexes = [models.Index(fields=["tenant", "email"]), models.Index(fields=["tenant", "phone"])]


class GroupBooking(BranchOwnedModel):
    """Rooms booked together. Each room is still its own reservation, so check-in, folios and fees work per room."""
    class Kind(models.TextChoices):
        FAMILY = "family"
        CORPORATE = "corporate"
        TOUR = "tour"
        EVENT = "event"
        CONFERENCE = "conference"
        PARTY = "party"

    reference = models.CharField(max_length=16, unique=True)
    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.FAMILY)
    organiser = models.ForeignKey(Guest, on_delete=models.PROTECT, related_name="organised_groups")
    corporate_account = models.ForeignKey("marketing.CorporateAccount", null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="+")
    check_in = models.DateField()
    check_out = models.DateField()
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")


class Reservation(BranchOwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        AWAITING_PAYMENT = "awaiting_payment"
        CONFIRMED = "confirmed"
        PARTIALLY_PAID = "partially_paid"
        CHECKED_IN = "checked_in"
        CHECKED_OUT = "checked_out"
        CANCELLED = "cancelled"
        NO_SHOW = "no_show"
        REFUNDED = "refunded"
        EXPIRED = "expired"

    class Source(models.TextChoices):
        ONLINE = "online"
        WALK_IN = "walk_in"
        PHONE = "phone"
        GROUP = "group"

    reference = models.CharField(max_length=16, unique=True)
    group = models.ForeignKey(GroupBooking, null=True, blank=True, on_delete=models.PROTECT, related_name="reservations")
    guest = models.ForeignKey(Guest, on_delete=models.PROTECT, related_name="reservations")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.WALK_IN)
    check_in = models.DateField()
    check_out = models.DateField()
    adults = models.PositiveSmallIntegerField(default=1)
    children = models.PositiveSmallIntegerField(default=0)
    hold_expires_at = models.DateTimeField(null=True, blank=True)
    currency = models.CharField(max_length=3)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    special_requests = models.TextField(blank=True)
    # for online bookings: when the guest agreed, and the words they agreed to
    accepted_terms = models.JSONField(null=True, blank=True)
    # how the guest chose to pay online (see payment_options.py), as it stood when booked; blank for staff bookings
    payment_option = models.CharField(max_length=20, blank=True)
    deposit_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    rate_discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)  # non-refundable saving
    package = models.ForeignKey("marketing.Package", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    package_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)  # included in subtotal
    corporate_account = models.ForeignKey("marketing.CorporateAccount", null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="+")  # discount is already inside the nightly rates
    cancellation_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cancelled_at = models.DateTimeField(null=True, blank=True)  # cancelled or marked no-show
    promotion = models.ForeignKey("marketing.Promotion", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    actual_check_in = models.DateTimeField(null=True, blank=True)
    actual_check_out = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(check_out__gt=models.F("check_in")), name="reservation_out_gt_in"),
            models.CheckConstraint(condition=models.Q(total__gte=0, amount_paid__gte=0), name="reservation_amounts_gte_0"),
        ]
        indexes = [models.Index(fields=["tenant", "branch", "status", "check_in"]), models.Index(fields=["tenant", "check_out"])]

    @property
    def nights(self):
        return (self.check_out - self.check_in).days

    @property
    def balance(self):
        return self.total - self.amount_paid


class ReservationRoom(BranchOwnedModel):
    """Inventory allocation. `is_active` rows hold inventory; the DB exclusion constraint (Postgres, see migration 0002)
    guarantees no two active rows for the same room/bed overlap in time."""
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="allocations")
    room = models.ForeignKey("rooms.Room", on_delete=models.PROTECT, related_name="allocations")
    bed = models.ForeignKey("rooms.Bed", null=True, blank=True, on_delete=models.PROTECT, related_name="allocations")
    check_in = models.DateField()
    check_out = models.DateField()
    price_per_night = models.DecimalField(max_digits=12, decimal_places=2)  # average over the stay
    nightly_rates = models.JSONField(default=dict, blank=True)  # {"2026-01-31": "120.00"}: the agreed price per night
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(check_out__gt=models.F("check_in")), name="alloc_out_gt_in")]
        indexes = [models.Index(fields=["room", "is_active", "check_in", "check_out"]),
                   models.Index(fields=["bed", "is_active", "check_in", "check_out"])]

    def rate_on(self, day):
        return Decimal(self.nightly_rates.get(day.isoformat(), self.price_per_night))

    def rates_between(self, first, last):
        """Agreed prices for the nights in [first, last)."""
        return {(first + timedelta(days=n)).isoformat(): self.rate_on(first + timedelta(days=n))
                for n in range((last - first).days)}

    @property
    def amount(self):
        """Agreed room price for the whole allocation."""
        return sum(self.rates_between(self.check_in, self.check_out).values(), Decimal("0.00"))


class BookingActivity(TenantOwnedModel):
    """Immutable history of everything that happens to a reservation."""
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="activities")
    action = models.CharField(max_length=50)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, blank=True)
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Booking activity is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Booking activity is immutable.")


class ReservationReminder(TenantOwnedModel):
    """That a reminder was sent; unique, so it is sent once."""
    class Kind(models.TextChoices):
        BOOKING = "booking"
        CHECK_IN = "check_in"
        CHECK_OUT = "check_out"

    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="reminders")
    kind = models.CharField(max_length=10, choices=Kind.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["reservation", "kind"], name="one_reminder_per_kind")]
