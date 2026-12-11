from django.db import models

from apps.core.models import BranchOwnedModel, TenantOwnedModel
from apps.core.validators import validate_image_upload


class Amenity(TenantOwnedModel):
    name = models.CharField(max_length=100)
    icon = models.CharField(max_length=50, blank=True)

    class Meta:
        verbose_name_plural = "amenities"
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="uniq_amenity_per_tenant")]

    def __str__(self):
        return self.name


class RoomCategory(TenantOwnedModel):
    """Configurable per tenant (Standard, Deluxe, Dormitory, ...)."""
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    is_shared = models.BooleanField(default=False, help_text="Bed-level inventory (dorm / shared hostel room).")
    base_price = models.DecimalField(max_digits=12, decimal_places=2)
    max_occupancy = models.PositiveSmallIntegerField(default=2)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "room categories"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_room_category_per_tenant"),
            models.CheckConstraint(condition=models.Q(base_price__gte=0), name="room_category_price_gte_0"),
        ]


class Room(BranchOwnedModel):
    class Status(models.TextChoices):
        AVAILABLE = "available"
        OCCUPIED = "occupied"
        RESERVED = "reserved"
        DIRTY = "dirty"
        CLEANING = "cleaning"
        OUT_OF_SERVICE = "out_of_service"
        MAINTENANCE = "maintenance"

    category = models.ForeignKey(RoomCategory, on_delete=models.PROTECT, related_name="rooms")
    number = models.CharField(max_length=20)
    name = models.CharField(max_length=150, blank=True)
    floor = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE, db_index=True)
    price_per_night = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                          help_text="Overrides the category base price when set.")
    max_adults = models.PositiveSmallIntegerField(default=2)
    max_children = models.PositiveSmallIntegerField(default=0)
    beds_count = models.PositiveSmallIntegerField(default=1)
    bed_configuration = models.CharField(max_length=100, blank=True)
    size_sqm = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    smoking_allowed = models.BooleanField(default=False)
    extra_bed_available = models.BooleanField(default=False)
    extra_bed_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    child_policy = models.CharField(max_length=300, blank=True)
    amenities = models.ManyToManyField(Amenity, blank=True, related_name="rooms")
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["branch", "number"], name="uniq_room_number_per_branch"),
            models.CheckConstraint(condition=models.Q(extra_bed_price__gte=0), name="room_extra_bed_price_gte_0"),
        ]
        indexes = [models.Index(fields=["tenant", "branch", "status"])]

    @property
    def effective_price(self):
        return self.price_per_night if self.price_per_night is not None else self.category.base_price

    def __str__(self):
        return f"{self.number}"


class Bed(BranchOwnedModel):
    """Bed-level inventory for dorms / shared hostel rooms."""
    class BedType(models.TextChoices):
        SINGLE = "single"
        DOUBLE = "double"
        BUNK_TOP = "bunk_top"
        BUNK_BOTTOM = "bunk_bottom"

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="beds")
    label = models.CharField(max_length=20)
    bed_type = models.CharField(max_length=12, choices=BedType.choices, default=BedType.SINGLE)
    price_per_night = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["room", "label"], name="uniq_bed_label_per_room")]


class RoomImage(TenantOwnedModel):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="rooms", validators=[validate_image_upload])
    caption = models.CharField(max_length=200, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    size_bytes = models.PositiveBigIntegerField(default=0)  # counted against the plan's picture storage

    def save(self, *args, **kwargs):
        if self._state.adding and self.image:
            from apps.tenants.billing import check_storage
            self.size_bytes = getattr(self.image, "size", 0) or 0
            check_storage(self.tenant, self.size_bytes)
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["sort_order", "created_at"]


class RoomBlock(BranchOwnedModel):
    """Period during which a room can't be sold (maintenance / out of service). Used by availability."""
    class Kind(models.TextChoices):
        MAINTENANCE = "maintenance"
        OUT_OF_SERVICE = "out_of_service"

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="blocks")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")),
                                              name="roomblock_end_gte_start")]
        indexes = [models.Index(fields=["room", "start_date", "end_date"])]
