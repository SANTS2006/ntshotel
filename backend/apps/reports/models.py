from datetime import date, timedelta
from decimal import Decimal

from django.db import models

from apps.core.models import TenantOwnedModel


class Expense(TenantOwnedModel):
    """Operating costs not recorded elsewhere (rent, utilities ...). Never edited or deleted, only voided."""
    CATEGORIES = ["rent", "utilities", "marketing", "insurance", "taxes_and_fees", "bank_charges", "transport",
                  "professional_services", "software", "other"]

    branch = models.ForeignKey("tenants.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    category = models.CharField(max_length=30, choices=[(c, c) for c in CATEGORIES])
    description = models.CharField(max_length=300)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    incurred_on = models.DateField()
    recorded_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    void_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="expense_gt_0")]
        indexes = [models.Index(fields=["tenant", "incurred_on"])]

    def delete(self, *args, **kwargs):
        raise PermissionError("Expenses are voided, not deleted.")


class FixedAsset(TenantOwnedModel):
    """Equipment, furniture, vehicles ... depreciated straight-line, month by month. Never edited or deleted:
    it is disposed of, which stops depreciation and books the gain or loss."""
    CATEGORIES = ["building", "furniture", "equipment", "vehicle", "computers", "other"]

    branch = models.ForeignKey("tenants.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=20, choices=[(c, c) for c in CATEGORIES])
    cost = models.DecimalField(max_digits=14, decimal_places=2)
    salvage_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    acquired_on = models.DateField()
    useful_life_months = models.PositiveIntegerField()
    disposed_on = models.DateField(null=True, blank=True)
    disposal_proceeds = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    disposal_reason = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(cost__gt=0, salvage_value__gte=0, salvage_value__lt=models.F("cost"),
                               useful_life_months__gt=0), name="asset_values_valid")]

    def accumulated(self, months):
        """Depreciation after `months` full months; rounding differences land in the last months."""
        months = max(0, min(months, self.useful_life_months))
        return ((self.cost - self.salvage_value) * months / self.useful_life_months).quantize(Decimal("0.01"))

    def month_index(self, day):
        """0 for the month of purchase."""
        return (day.year - self.acquired_on.year) * 12 + day.month - self.acquired_on.month

    def charge_for(self, month_end):
        """Depreciation for the month ending on `month_end`; nothing from the month of disposal onwards."""
        if self.disposed_on and month_end > self.disposed_on:
            return Decimal("0.00")
        i = self.month_index(month_end)
        return Decimal("0.00") if i < 0 else self.accumulated(i + 1) - self.accumulated(i)

    @property
    def book_value(self):
        """Cost less the depreciation of every month completed before today (or before disposal)."""
        until = self.disposed_on or date.today()
        done = self.month_index(until) + (1 if (until + timedelta(days=1)).day == 1 and self.disposed_on else 0)
        return self.cost - self.accumulated(done)

    def delete(self, *args, **kwargs):
        raise PermissionError("Assets are disposed of, not deleted.")
