from django.db import models

from apps.core.models import BaseModel, BranchOwnedModel, TenantOwnedModel


class Payment(BranchOwnedModel):
    """One money movement attempt. Never deleted; corrections are reversals."""
    class Status(models.TextChoices):
        PENDING = "pending"
        COMPLETED = "completed"
        FAILED = "failed"
        EXPIRED = "expired"
        CANCELLED = "cancelled"
        REVERSED = "reversed"

    class Provider(models.TextChoices):
        MANUAL = "manual"
        MONIME = "monime"

    reference = models.CharField(max_length=20, unique=True)
    reservation = models.ForeignKey("reservations.Reservation", on_delete=models.PROTECT, related_name="payments")
    folio_line = models.OneToOneField("frontdesk.FolioLine", null=True, blank=True, on_delete=models.PROTECT, related_name="payment")
    provider = models.CharField(max_length=10, choices=Provider.choices)
    method = models.CharField(max_length=20)  # cash, bank_transfer, mobile_money, card, online
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    idempotency_key = models.CharField(max_length=64, null=True, blank=True)
    external_reference = models.CharField(max_length=100, blank=True)  # bank/momo txn ref for manual entries
    provider_session_id = models.CharField(max_length=100, blank=True, db_index=True)
    provider_order_number = models.CharField(max_length=100, blank=True)
    # the hotel's Monime account an online payment was sent into; blank if the hotel had none of its own then
    financial_account_id = models.CharField(max_length=100, blank=True)
    checkout_url = models.URLField(max_length=500, blank=True)
    needs_review = models.BooleanField(default=False)  # money received that could not be applied normally
    review_note = models.CharField(max_length=300, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    review_resolution = models.CharField(max_length=300, blank=True)  # what was done about it
    recorded_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)
    shift = models.ForeignKey("cashiering.CashierShift", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="booking_payments")  # set for cash

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_amount_gt_0"),
            models.UniqueConstraint(fields=["tenant", "idempotency_key"], condition=models.Q(idempotency_key__isnull=False),
                                    name="uniq_payment_idempotency_key"),
            # At most one open provider checkout per reservation (duplicate-payment guard).
            models.UniqueConstraint(fields=["reservation"], condition=models.Q(status="pending", provider="monime"),
                                    name="uniq_pending_monime_payment"),
        ]
        indexes = [models.Index(fields=["tenant", "branch", "status", "-created_at"])]

    def delete(self, *args, **kwargs):
        raise PermissionError("Payments are never deleted.")


class Receipt(BranchOwnedModel):
    number = models.CharField(max_length=20, unique=True)
    payment = models.OneToOneField(Payment, on_delete=models.PROTECT, related_name="receipt")
    reservation = models.ForeignKey("reservations.Reservation", on_delete=models.PROTECT, related_name="receipts")

    def delete(self, *args, **kwargs):
        raise PermissionError("Receipts are never deleted.")


class WebhookEvent(BaseModel):
    """Replay protection: each provider event id is processed once. Only identifiers are stored, not payloads."""
    provider = models.CharField(max_length=10)
    event_id = models.CharField(max_length=100)
    name = models.CharField(max_length=100)
    object_id = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "event_id"], name="uniq_webhook_event")]


class BookingRefund(BranchOwnedModel):
    """Money returned on a room booking. Append-only."""
    number = models.CharField(max_length=20, unique=True)
    reservation = models.ForeignKey("reservations.Reservation", on_delete=models.PROTECT, related_name="refunds")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    method = models.CharField(max_length=20)
    reference = models.CharField(max_length=100, blank=True)
    reason = models.CharField(max_length=300)
    recorded_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    shift = models.ForeignKey("cashiering.CashierShift", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="booking_refunds")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="booking_refund_gt_0")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Refunds are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Refunds are immutable.")


class RefundPayout(BranchOwnedModel):
    """A refund sent to the guest's mobile money through Monime. It becomes a BookingRefund only once Monime
    reports it completed. Never deleted."""
    class Status(models.TextChoices):
        REQUESTED = "requested"    # waiting for a second person
        SENDING = "sending"        # sent to Monime, outcome not yet known
        PROCESSING = "processing"
        COMPLETED = "completed"
        FAILED = "failed"
        CANCELLED = "cancelled"

    OPEN = (Status.REQUESTED, Status.SENDING, Status.PROCESSING)

    reservation = models.ForeignKey("reservations.Reservation", on_delete=models.PROTECT, related_name="refund_payouts")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    provider_id = models.CharField(max_length=10)
    phone = models.CharField(max_length=20)
    reason = models.CharField(max_length=300)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REQUESTED)
    requested_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    approved_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    sent_at = models.DateTimeField(null=True, blank=True)  # first attempt
    provider_payout_id = models.CharField(max_length=100, blank=True, db_index=True)
    failure_code = models.CharField(max_length=60, blank=True)
    refund = models.OneToOneField(BookingRefund, null=True, blank=True, on_delete=models.PROTECT, related_name="payout")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="refund_payout_gt_0"),
            models.UniqueConstraint(fields=["reservation"], name="one_open_refund_payout",
                                    condition=models.Q(status__in=["requested", "sending", "processing"])),
        ]

    def delete(self, *args, **kwargs):
        raise PermissionError("Refund payouts are never deleted.")


class InvoiceCounter(models.Model):
    """The last number used per hotel and document kind. Locked while a number is taken, so there are no gaps."""
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "kind"], name="uniq_invoice_counter")]


class Invoice(BranchOwnedModel):
    """An issued, numbered document. It is a frozen copy: corrections are made with a credit note."""
    class Kind(models.TextChoices):
        INVOICE = "invoice"
        CREDIT_NOTE = "credit_note"
        DEBIT_NOTE = "debit_note"

    reservation = models.ForeignKey("reservations.Reservation", on_delete=models.PROTECT, related_name="invoices")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    sequence = models.PositiveIntegerField()
    number = models.CharField(max_length=30)
    currency = models.CharField(max_length=3)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    paid_at_issue = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    content = models.JSONField()  # seller, guest, lines and totals exactly as issued
    credits = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="adjustments")
    reason = models.CharField(max_length=300, blank=True)
    issued_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "kind", "sequence"], name="uniq_invoice_sequence")]
        indexes = [models.Index(fields=["tenant", "created_at"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Issued invoices cannot be changed; raise a credit note.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Issued invoices cannot be deleted; raise a credit note.")


class InvoiceRecord(models.Model):
    """What happens to an issued document afterwards, kept apart so the document itself never changes."""
    invoice = models.OneToOneField(Invoice, primary_key=True, on_delete=models.PROTECT, related_name="record")
    original_taken_at = models.DateTimeField(null=True, blank=True)  # only one original is ever produced
    original_taken_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL,
                                          related_name="+")
    fiscal_reference = models.CharField(max_length=60, blank=True)  # number from the tax authority's cash register


class Withdrawal(TenantOwnedModel):
    """Money the hotel took out of its own Monime account. See withdrawals.py. Never deleted."""
    class Status(models.TextChoices):
        SENDING = "sending"  # sent to Monime, outcome not yet known
        PROCESSING = "processing"
        COMPLETED = "completed"
        FAILED = "failed"

    OPEN = (Status.SENDING, Status.PROCESSING)

    number = models.CharField(max_length=20, unique=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    provider_id = models.CharField(max_length=10)
    phone = models.CharField(max_length=20)
    financial_account_id = models.CharField(max_length=100)  # where the money came from
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SENDING)
    requested_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    idempotency_key = models.CharField(max_length=64)
    sent_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    provider_payout_id = models.CharField(max_length=100, blank=True, db_index=True)
    failure_code = models.CharField(max_length=60, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="withdrawal_gt_0"),
            models.UniqueConstraint(fields=["tenant", "idempotency_key"], name="uniq_withdrawal_key"),
            models.UniqueConstraint(fields=["tenant"], name="one_open_withdrawal",
                                    condition=models.Q(status__in=["sending", "processing"])),
        ]

    def delete(self, *args, **kwargs):
        raise PermissionError("Withdrawals are never deleted.")
