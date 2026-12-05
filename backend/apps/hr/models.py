from django.db import models

from apps.core.models import TenantOwnedModel


class Employee(TenantOwnedModel):
    """HR record for a staff account. The branch is the account's branch (not duplicated here)."""
    user = models.OneToOneField("accounts.User", on_delete=models.PROTECT, related_name="employee")
    department = models.ForeignKey("tenants.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    employee_number = models.CharField(max_length=30)
    job_title = models.CharField(max_length=100, blank=True)
    hire_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    rest_days = models.CharField(max_length=30, blank=True)  # e.g. "tue,wed"; blank = the hotel's rest days

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "employee_number"], name="uniq_employee_number_per_tenant")]


class Attendance(TenantOwnedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="attendance")
    clock_in = models.DateTimeField()
    clock_out = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee"], condition=models.Q(clock_out__isnull=True),
                                               name="one_open_attendance_per_employee")]


class LeaveRequest(TenantOwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        CANCELLED = "cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_requests")
    kind = models.CharField(max_length=30)  # annual, sick, ...
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    # Working dates taken, fixed at approval so later changes to rest days or holidays do not rewrite history.
    counted = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")), name="leave_end_gte_start")]


class RosterShift(TenantOwnedModel):
    """A planned shift on the rota. Attendance records what actually happened."""
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="shifts")
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()  # at or before start_time = ends the next day
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee", "date", "start_time"], name="uniq_roster_start")]
        indexes = [models.Index(fields=["tenant", "date"])]


class PublicHoliday(TenantOwnedModel):
    """A day the hotel does not count as leave. Entered by the hotel; none are assumed."""
    date = models.DateField()
    name = models.CharField(max_length=100)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "date"], name="uniq_holiday_per_day")]


class PerformanceReview(TenantOwnedModel):
    """A manager's own assessment. Ratings are 1 (poor) to 5 (excellent)."""
    CRITERIA = ("quality", "punctuality", "teamwork", "guest_service")

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="reviews")
    period_start = models.DateField()
    period_end = models.DateField()
    quality = models.PositiveSmallIntegerField()
    punctuality = models.PositiveSmallIntegerField()
    teamwork = models.PositiveSmallIntegerField()
    guest_service = models.PositiveSmallIntegerField()
    comments = models.CharField(max_length=2000, blank=True)
    goals = models.CharField(max_length=2000, blank=True)
    reviewer = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    employee_comment = models.CharField(max_length=1000, blank=True)

    @property
    def overall(self):
        return round(sum(getattr(self, c) for c in self.CRITERIA) / len(self.CRITERIA), 2)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(period_end__gte=models.F("period_start")), name="review_period_order"),
            models.CheckConstraint(
                condition=models.Q(quality__range=(1, 5), punctuality__range=(1, 5), teamwork__range=(1, 5),
                                   guest_service__range=(1, 5)), name="review_ratings_1_to_5"),
        ]
