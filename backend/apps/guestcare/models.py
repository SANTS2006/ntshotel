from django.db import models

from apps.core.models import BranchOwnedModel, TenantOwnedModel
from apps.core.validators import validate_image_upload


class LostItem(BranchOwnedModel):
    class Status(models.TextChoices):
        FOUND = "found"
        CLAIMED = "claimed"
        RETURNED = "returned"
        DISPOSED = "disposed"

    description = models.CharField(max_length=300)
    location_found = models.CharField(max_length=150)
    image = models.ImageField(upload_to="lost_found", blank=True, validators=[validate_image_upload])
    found_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.FOUND)
    claimant_name = models.CharField(max_length=200, blank=True)
    claimant_contact = models.CharField(max_length=150, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)


class Complaint(BranchOwnedModel):
    class Status(models.TextChoices):
        OPEN = "open"
        IN_PROGRESS = "in_progress"
        RESOLVED = "resolved"

    reservation = models.ForeignKey("reservations.Reservation", null=True, blank=True, on_delete=models.PROTECT, related_name="complaints")
    submitted_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    category = models.CharField(max_length=60)
    description = models.TextField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    assigned_to = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    response = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)


class Notification(TenantOwnedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=40)
    title = models.CharField(max_length=150)
    body = models.CharField(max_length=300, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "read_at", "-created_at"])]


class ErasureRequest(BranchOwnedModel):
    """A guest asking for their details to be removed, and what the hotel decided."""
    class Status(models.TextChoices):
        PENDING = "pending"
        COMPLETED = "completed"
        REFUSED = "refused"

    guest = models.ForeignKey("reservations.Guest", on_delete=models.PROTECT, related_name="erasure_requests")
    requested_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["guest"], condition=models.Q(status="pending"),
                                               name="one_pending_erasure_per_guest")]
