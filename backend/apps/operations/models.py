import secrets

from django.db import models

from apps.core.models import BaseModel, BranchOwnedModel, TenantOwnedModel
from apps.core.validators import validate_image_upload


class Priority(models.TextChoices):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class HousekeepingTask(BranchOwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending"          # room dirty, nobody assigned
        ASSIGNED = "assigned"
        IN_PROGRESS = "in_progress"
        CLEANED = "cleaned"          # awaiting inspection
        DONE = "done"                # inspected (or inspection not required) - ready for occupancy
        CANCELLED = "cancelled"

    OPEN = (Status.PENDING, Status.ASSIGNED, Status.IN_PROGRESS, Status.CLEANED)

    room = models.ForeignKey("rooms.Room", on_delete=models.PROTECT, related_name="housekeeping_tasks")
    assigned_to = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.NORMAL)
    instructions = models.CharField(max_length=500, blank=True)
    scheduled_for = models.DateField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    cleaned_at = models.DateTimeField(null=True, blank=True)
    inspected_at = models.DateTimeField(null=True, blank=True)
    inspected_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    notes = models.TextField(blank=True)  # damaged / missing items, inspection comments

    class Meta:
        constraints = [models.UniqueConstraint(fields=["room"], name="one_open_housekeeping_task_per_room",
                                               condition=models.Q(status__in=["pending", "assigned", "in_progress", "cleaned"]))]
        indexes = [models.Index(fields=["tenant", "branch", "status"]), models.Index(fields=["assigned_to", "status"])]


class MaintenanceTicket(BranchOwnedModel):
    class Category(models.TextChoices):
        ELECTRICAL = "electrical"
        PLUMBING = "plumbing"
        AIR_CONDITIONING = "air_conditioning"
        FURNITURE = "furniture"
        EQUIPMENT = "equipment"
        STRUCTURAL = "structural"
        INTERNET = "internet"
        OTHER = "other"

    class Status(models.TextChoices):
        REPORTED = "reported"
        ASSIGNED = "assigned"
        IN_PROGRESS = "in_progress"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    OPEN = (Status.REPORTED, Status.ASSIGNED, Status.IN_PROGRESS)

    room = models.ForeignKey("rooms.Room", null=True, blank=True, on_delete=models.PROTECT, related_name="maintenance_tickets")
    location = models.CharField(max_length=150, blank=True)
    category = models.CharField(max_length=20, choices=Category.choices)
    description = models.TextField()
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REPORTED)
    reported_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    assigned_to = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    scheduled_for = models.DateField(null=True, blank=True)
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    materials = models.TextField(blank=True)
    resolution = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    image = models.ImageField(upload_to="maintenance", blank=True, validators=[validate_image_upload])
    block = models.ForeignKey("rooms.RoomBlock", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(cost__gte=0), name="maintenance_cost_gte_0")]
        indexes = [models.Index(fields=["tenant", "branch", "status"]), models.Index(fields=["room", "status"])]


class Service(TenantOwnedModel):
    class Category(models.TextChoices):
        FOOD = "food"
        ROOM_SERVICE = "room_service"
        LAUNDRY = "laundry"
        TRANSPORT = "transport"
        WELLNESS = "wellness"
        AMENITY = "amenity"
        OTHER = "other"

    name = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    schedule = models.CharField(max_length=150, blank=True)
    image = models.ImageField(upload_to="services", blank=True, validators=[validate_image_upload])
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_service_per_tenant"),
            models.CheckConstraint(condition=models.Q(price__gte=0), name="service_price_gte_0"),
        ]


class ServiceRequest(BranchOwnedModel):
    class Kind(models.TextChoices):
        ORDER = "order"
        HOUSEKEEPING = "housekeeping"
        MAINTENANCE = "maintenance"
        AMENITY = "amenity"
        RECEPTION = "reception"
        TRANSPORT = "transport"
        SPECIAL = "special"

    class Status(models.TextChoices):
        NEW = "new"
        ACCEPTED = "accepted"
        IN_PROGRESS = "in_progress"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    room = models.ForeignKey("rooms.Room", null=True, blank=True, on_delete=models.PROTECT, related_name="service_requests")
    reservation = models.ForeignKey("reservations.Reservation", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="service_requests")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    notes = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=10, default="staff")  # staff | qr
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    folio_line = models.OneToOneField("frontdesk.FolioLine", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="service_request")

    class Meta:
        indexes = [models.Index(fields=["tenant", "branch", "status", "-created_at"])]


class ServiceRequestItem(BaseModel):
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="items")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveSmallIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)  # price at time of ordering


def qr_token():
    return secrets.token_urlsafe(24)


class QRCode(BranchOwnedModel):
    class Kind(models.TextChoices):
        ROOM = "room"
        TABLE = "table"
        RECEPTION = "reception"
        FACILITY = "facility"

    token = models.CharField(max_length=40, unique=True, default=qr_token, editable=False)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    room = models.ForeignKey("rooms.Room", null=True, blank=True, on_delete=models.CASCADE, related_name="qr_codes")
    label = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)
