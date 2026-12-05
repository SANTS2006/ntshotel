from django.db import models

from apps.core.models import BaseModel, BranchOwnedModel, TenantOwnedModel
from apps.core.validators import validate_image_upload


class MenuItem(TenantOwnedModel):
    category = models.CharField(max_length=80)  # Breakfast, Mains, Drinks... free-form per hotel
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    image = models.ImageField(upload_to="menu", blank=True, validators=[validate_image_upload])
    is_available = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_menu_item_per_tenant"),
            models.CheckConstraint(condition=models.Q(price__gte=0), name="menu_item_price_gte_0"),
        ]


class Order(BranchOwnedModel):
    class Status(models.TextChoices):
        PLACED = "placed"
        PREPARING = "preparing"
        READY = "ready"
        SERVED = "served"
        CANCELLED = "cancelled"

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLACED)
    table = models.CharField(max_length=30, blank=True)
    room = models.ForeignKey("rooms.Room", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    notes = models.CharField(max_length=300, blank=True)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    # Settled either through the sales ledger (cashiering.SalePayment, related_name "ledger") ...
    # ... or charged to a guest's folio.
    folio_line = models.OneToOneField("frontdesk.FolioLine", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        indexes = [models.Index(fields=["tenant", "branch", "status", "-created_at"])]

    @property
    def paid(self):
        from apps.cashiering.models import net_paid
        return net_paid(self.ledger.all())

    @property
    def settlement(self):
        if self.folio_line_id:
            return "charged_to_room"
        if self.total and self.paid >= self.total:
            return "paid"
        if any(e.entry == "refund" for e in self.ledger.all()):
            return "partially_refunded" if self.paid else "refunded"
        return "unpaid"


class OrderItem(BaseModel):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveSmallIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    notes = models.CharField(max_length=150, blank=True)
