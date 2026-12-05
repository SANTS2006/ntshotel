from django.db import models

from apps.core.models import TenantOwnedModel


class SalaryStructure(TenantOwnedModel):
    """Append-only salary history: the latest structure effective on a period's last day applies."""
    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="salaries")
    effective_from = models.DateField()
    basic = models.DecimalField(max_digits=12, decimal_places=2)
    # [{"name": "Housing", "kind": "earning"|"deduction", "calc": "fixed"|"percent", "value": "10.00"}]
    components = models.JSONField(default=list)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(basic__gte=0), name="salary_basic_gte_0")]
        indexes = [models.Index(fields=["employee", "-effective_from"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Salary history is immutable; add a new structure.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Salary history is immutable.")


class PayrollPeriod(TenantOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        SUBMITTED = "submitted"
        APPROVED = "approved"
        PAID = "paid"

    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    prepared_by = models.ForeignKey("accounts.User", null=True, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "year", "month"], name="uniq_payroll_month"),
            models.CheckConstraint(condition=models.Q(month__gte=1, month__lte=12), name="payroll_month_range"),
        ]


class Adjustment(TenantOwnedModel):
    """One-off bonus, overtime, loan or advance recovery for a single period."""
    period = models.ForeignKey(PayrollPeriod, on_delete=models.CASCADE, related_name="adjustments")
    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=10, choices=[("earning", "Earning"), ("deduction", "Deduction")])
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="adjustment_gt_0")]


class Payslip(TenantOwnedModel):
    period = models.ForeignKey(PayrollPeriod, on_delete=models.CASCADE, related_name="payslips")
    employee = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="payslips")
    currency = models.CharField(max_length=3)
    basic = models.DecimalField(max_digits=12, decimal_places=2)
    earnings = models.DecimalField(max_digits=12, decimal_places=2)
    deductions = models.DecimalField(max_digits=12, decimal_places=2)
    net = models.DecimalField(max_digits=12, decimal_places=2)
    lines = models.JSONField(default=list)  # snapshot, so later salary changes never alter history
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=20, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    paid_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["period", "employee"], name="uniq_payslip_per_period")]
