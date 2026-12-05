from decimal import Decimal

from django.db import models

from apps.core.models import BaseModel, BranchOwnedModel, TenantOwnedModel

QTY = {"max_digits": 12, "decimal_places": 2}


class Supplier(TenantOwnedModel):
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=80, blank=True)
    contact_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="uniq_supplier_per_tenant")]


class InventoryItem(BranchOwnedModel):
    CATEGORIES = ["food", "beverages", "cleaning", "toiletries", "guest_amenities", "maintenance", "furniture",
                  "equipment", "office", "other"]

    name = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=[(c, c) for c in CATEGORIES])
    unit = models.CharField(max_length=20, default="unit")
    quantity = models.DecimalField(**QTY, default=0)  # only changed through stock movements
    min_level = models.DecimalField(**QTY, default=0)
    average_cost = models.DecimalField(max_digits=14, decimal_places=4, default=0)  # weighted average of receipts
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["branch", "name"], name="uniq_item_per_branch"),
            models.CheckConstraint(condition=models.Q(quantity__gte=0), name="stock_not_negative"),
        ]


class PurchaseOrder(BranchOwnedModel):
    class Status(models.TextChoices):
        REQUESTED = "requested"
        APPROVED = "approved"
        REJECTED = "rejected"
        PARTIAL = "partial"
        RECEIVED = "received"

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="orders")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REQUESTED)
    requested_by = models.ForeignKey("accounts.User", null=True, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    notes = models.CharField(max_length=500, blank=True)
    invoice_number = models.CharField(max_length=80, blank=True)

    @property
    def total(self):
        return sum((line.quantity * line.unit_cost for line in self.lines.all()), Decimal("0"))

    @property
    def received_value(self):
        return sum((line.received_quantity * line.unit_cost for line in self.lines.all()), Decimal("0"))

    @property
    def paid(self):
        return sum((p.amount for p in self.payments.all()), Decimal("0"))

    @property
    def outstanding(self):
        return (self.received_value - self.paid).quantize(Decimal("0.01"))


class PurchaseLine(BaseModel):
    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(**QTY)
    unit_cost = models.DecimalField(**QTY)
    received_quantity = models.DecimalField(**QTY, default=0)


class _AppendOnly(BranchOwnedModel):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("This record is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("This record is immutable.")


class StockMovement(_AppendOnly):
    KINDS = ["received", "issued", "damaged", "expired", "adjustment"]

    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=12, choices=[(k, k) for k in KINDS])
    change = models.DecimalField(**QTY)  # signed
    balance_after = models.DecimalField(**QTY)
    unit_cost = models.DecimalField(max_digits=14, decimal_places=4, default=0)  # value of one unit when moved
    reason = models.CharField(max_length=300, blank=True)
    purchase_order = models.ForeignKey(PurchaseOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    user = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")


class SupplierPayment(_AppendOnly):
    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(**QTY)
    method = models.CharField(max_length=20)
    reference = models.CharField(max_length=100, blank=True)
    recorded_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="supplier_payment_gt_0")]
