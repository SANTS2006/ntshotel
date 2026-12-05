from django.db import models
from django.db.models import Sum

from apps.core.models import BranchOwnedModel


class Folio(BranchOwnedModel):
    """A guest's running account for one stay. Balance = sum of signed lines (charges +, payments/credits -)."""
    class Status(models.TextChoices):
        OPEN = "open"
        CLOSED = "closed"

    reservation = models.OneToOneField("reservations.Reservation", on_delete=models.PROTECT, related_name="folio")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    currency = models.CharField(max_length=3)

    @property
    def balance(self):
        return self.lines.aggregate(s=Sum("amount"))["s"] or 0


class FolioLine(BranchOwnedModel):
    """Append-only. Mistakes are corrected with a reversing line, never by editing or deleting."""
    class Kind(models.TextChoices):
        ROOM_CHARGE = "room_charge"
        EXTRA_NIGHT = "extra_night"
        TAX = "tax"
        SERVICE = "service"
        RESTAURANT = "restaurant"
        MINIBAR = "minibar"
        LATE_CHECKOUT = "late_checkout"
        DISCOUNT = "discount"
        ADJUSTMENT = "adjustment"
        PAYMENT = "payment"
        REVERSAL = "reversal"
        PACKAGE = "package"
        REFUND = "refund"  # money given back to the guest (a debit that offsets a credit balance)

    folio = models.ForeignKey(Folio, on_delete=models.PROTECT, related_name="lines")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=20, blank=True)  # for payments: cash, mobile_money, ...
    idempotency_key = models.CharField(max_length=64, null=True, blank=True)
    reverses = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by")
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(fields=["folio", "idempotency_key"], condition=models.Q(idempotency_key__isnull=False),
                                    name="uniq_folio_idempotency_key"),
            models.CheckConstraint(condition=~models.Q(amount=0), name="folioline_amount_nonzero"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Folio lines are immutable; post a reversal instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Folio lines are immutable; post a reversal instead.")
