from django.db import models

from apps.core.models import BranchOwnedModel


class Venue(BranchOwnedModel):
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    capacity = models.PositiveIntegerField()
    price_per_day = models.DecimalField(max_digits=12, decimal_places=2)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["branch", "name"], name="uniq_venue_per_branch")]


class EventInquiry(BranchOwnedModel):
    class Status(models.TextChoices):
        NEW = "new"
        QUOTED = "quoted"
        BOOKED = "booked"
        CLOSED = "closed"

    name = models.CharField(max_length=200)
    email = models.EmailField()
    phone = models.CharField(max_length=30)
    event_type = models.CharField(max_length=60)
    expected_date = models.DateField()
    expected_guests = models.PositiveIntegerField()
    venue = models.ForeignKey(Venue, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    requirements = models.TextField(blank=True)
    budget = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.NEW)
    quoted_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    quote_notes = models.TextField(blank=True)


class EventBooking(BranchOwnedModel):
    class Status(models.TextChoices):
        TENTATIVE = "tentative"
        CONFIRMED = "confirmed"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    HOLDING = (Status.TENTATIVE, Status.CONFIRMED)

    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="bookings")
    inquiry = models.ForeignKey(EventInquiry, null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")
    title = models.CharField(max_length=200)
    client_name = models.CharField(max_length=200)
    client_email = models.EmailField(blank=True)
    client_phone = models.CharField(max_length=30, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()  # inclusive
    guests = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.TENTATIVE)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")), name="event_end_gte_start"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="event_amount_gte_0"),
        ]
        indexes = [models.Index(fields=["venue", "start_date", "end_date"])]

    @property
    def paid(self):
        from apps.cashiering.models import net_paid
        return net_paid(self.ledger.all())

    @property
    def balance(self):
        return self.amount - self.paid
