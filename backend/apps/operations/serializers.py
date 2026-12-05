from decimal import Decimal

from rest_framework import serializers

from apps.accounts.models import User
from apps.core.fields import TenantPrimaryKeyField
from apps.rooms.models import Room
from apps.tenants.models import Branch

from .models import HousekeepingTask, MaintenanceTicket, Priority, QRCode, Service, ServiceRequest, ServiceRequestItem


class HousekeepingTaskSerializer(serializers.ModelSerializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all())
    room_number = serializers.CharField(source="room.number", read_only=True)

    class Meta:
        model = HousekeepingTask
        fields = ["id", "room", "room_number", "assigned_to", "status", "priority", "instructions", "scheduled_for",
                  "started_at", "cleaned_at", "inspected_at", "notes"]
        read_only_fields = ["id", "assigned_to", "status", "started_at", "cleaned_at", "inspected_at", "notes"]


class AssignSerializer(serializers.Serializer):
    assignee = serializers.PrimaryKeyRelatedField(queryset=User.objects.all())  # tenant/role checked in service


class NotesSerializer(serializers.Serializer):
    notes = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")


class InspectSerializer(NotesSerializer):
    passed = serializers.BooleanField()


class TicketSerializer(serializers.ModelSerializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all(), required=False, allow_null=True)
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    room_number = serializers.CharField(source="room.number", read_only=True, default=None)

    class Meta:
        model = MaintenanceTicket
        fields = ["id", "branch", "room", "room_number", "location", "category", "description", "priority", "status",
                  "assigned_to", "scheduled_for", "cost", "materials", "resolution", "completed_at", "image", "created_at"]
        read_only_fields = ["id", "status", "assigned_to", "scheduled_for", "cost", "materials", "resolution", "completed_at"]


class TicketUpdateSerializer(serializers.Serializer):
    assignee = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False)
    priority = serializers.ChoiceField(choices=Priority.choices, required=False)
    scheduled_for = serializers.DateField(required=False)


class TicketCloseSerializer(serializers.Serializer):
    resolution = serializers.CharField(max_length=2000)
    cost = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"), default=Decimal("0"))
    materials = serializers.CharField(required=False, allow_blank=True, default="")
    cancelled = serializers.BooleanField(default=False)


class ServiceSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"))

    class Meta:
        model = Service
        fields = ["id", "name", "category", "description", "price", "schedule", "image", "is_active"]
        read_only_fields = ["id"]
        validators = []

    def validate_name(self, value):
        qs = Service.objects.filter(tenant=self.context["request"].user.tenant, name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A service with this name already exists.")
        return value


class ItemSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="service.name", read_only=True)

    class Meta:
        model = ServiceRequestItem
        fields = ["name", "quantity", "unit_price"]


class ServiceRequestSerializer(serializers.ModelSerializer):
    items = ItemSerializer(many=True, read_only=True)
    room_number = serializers.CharField(source="room.number", read_only=True, default=None)

    class Meta:
        model = ServiceRequest
        fields = ["id", "kind", "status", "room", "room_number", "reservation", "notes", "source", "total", "items", "created_at"]


class OrderItemInput(serializers.Serializer):
    service = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=50)


class RequestInputSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=ServiceRequest.Kind.choices)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")
    items = OrderItemInput(many=True, required=False, default=list, max_length=20)
    booking_reference = serializers.CharField(required=False, allow_blank=True, max_length=16, default="")  # QR portal
    room = serializers.UUIDField(required=False)  # staff


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ServiceRequest.Status.choices)


class QRCodeSerializer(serializers.ModelSerializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all(), required=False, allow_null=True)
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)

    class Meta:
        model = QRCode
        fields = ["id", "branch", "kind", "room", "label", "token", "is_active"]
        read_only_fields = ["id", "token"]
