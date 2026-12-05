from decimal import Decimal

from django.db import models

from apps.core.models import BranchOwnedModel


class CashierShift(BranchOwnedModel):
    class Status(models.TextChoices):
        OPEN = "open"
        CLOSED = "closed"       # awaiting manager approval
        APPROVED = "approved"

    cashier = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="shifts")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    opening_balance = models.DecimalField(max_digits=12, decimal_places=2)
    closed_at = models.DateTimeField(null=True, blank=True)
    cash_received = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    expected_balance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    actual_balance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    discrepancy = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    approved_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cashier"], condition=models.Q(status="open"), name="one_open_shift_per_cashier"),
            models.CheckConstraint(condition=models.Q(opening_balance__gte=0), name="shift_opening_gte_0"),
        ]


class CashMovement(BranchOwnedModel):
    """Money taken out of the drawer during a shift. Append-only."""
    class Kind(models.TextChoices):
        EXPENSE = "expense"
        REFUND = "refund"

    shift = models.ForeignKey(CashierShift, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=300)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="cash_movement_gt_0")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Cash movements are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Cash movements are immutable.")


class SalePayment(BranchOwnedModel):
    """Ledger for restaurant and event money. Append-only: a correction is a new row pointing at the original.
    `reversal` = the payment was recorded by mistake; `refund` = money was given back."""
    class Entry(models.TextChoices):
        PAYMENT = "payment"
        REFUND = "refund"
        REVERSAL = "reversal"

    order = models.ForeignKey("restaurant.Order", null=True, blank=True, on_delete=models.PROTECT, related_name="ledger")
    event = models.ForeignKey("events.EventBooking", null=True, blank=True, on_delete=models.PROTECT, related_name="ledger")
    entry = models.CharField(max_length=10, choices=Entry.choices, default=Entry.PAYMENT)
    original = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrections")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    method = models.CharField(max_length=20)
    reference = models.CharField(max_length=100, blank=True)
    reason = models.CharField(max_length=300, blank=True)
    number = models.CharField(max_length=20, unique=True)  # receipt number
    recorded_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    shift = models.ForeignKey(CashierShift, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="sale_payment_gt_0"),
            models.CheckConstraint(
                condition=models.Q(order__isnull=False, event__isnull=True) | models.Q(order__isnull=True, event__isnull=False),
                name="sale_payment_one_target"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Payments are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Payments are immutable.")


def net_paid(entries):
    return sum((e.amount if e.entry == "payment" else -e.amount for e in entries), Decimal("0.00"))
