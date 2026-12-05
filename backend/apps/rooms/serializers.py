from rest_framework import serializers

from apps.core.fields import TenantPrimaryKeyField
from apps.tenants.models import Branch

from .models import Amenity, Bed, Room, RoomBlock, RoomCategory, RoomImage


class AmenitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Amenity
        fields = ["id", "name", "icon"]
        read_only_fields = ["id"]


class RoomCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = RoomCategory
        fields = ["id", "name", "description", "is_shared", "base_price", "max_occupancy", "is_active"]
        read_only_fields = ["id"]

    def validate_name(self, value):
        qs = RoomCategory.objects.filter(tenant=self.context["request"].user.tenant, name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A category with this name already exists.")
        return value


class RoomImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoomImage
        fields = ["id", "image", "caption", "sort_order"]
        read_only_fields = ["id"]


class BedSerializer(serializers.ModelSerializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all())

    class Meta:
        model = Bed
        fields = ["id", "room", "label", "bed_type", "price_per_night", "is_active"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        room = attrs.get("room") or self.instance.room
        if self.instance and "room" in attrs and attrs["room"] != self.instance.room:
            raise serializers.ValidationError({"room": "A bed cannot be moved to another room."})
        if not room.category.is_shared:
            raise serializers.ValidationError({"room": "Beds can only be added to shared-accommodation rooms."})
        label = attrs.get("label")
        if label and Bed.objects.filter(room=room, label=label).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError({"label": "Bed label already exists in this room."})
        return attrs

    def create(self, validated_data):
        validated_data["branch"] = validated_data["room"].branch  # branch always derived from the room
        return super().create(validated_data)


class RoomSerializer(serializers.ModelSerializer):
    category = TenantPrimaryKeyField(queryset=RoomCategory.objects.all())
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    amenities = TenantPrimaryKeyField(queryset=Amenity.objects.all(), many=True, required=False)
    images = RoomImageSerializer(many=True, read_only=True)
    effective_price = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = Room
        fields = ["id", "branch", "category", "number", "name", "floor", "description", "status", "price_per_night",
                  "effective_price", "max_adults", "max_children", "beds_count", "bed_configuration", "size_sqm",
                  "smoking_allowed", "extra_bed_available", "extra_bed_price", "child_policy", "amenities",
                  "images", "is_active"]
        read_only_fields = ["id", "status"]  # status changes go through the audited set-status action
        validators = []  # (branch, number) uniqueness is checked in validate() so branch can be derived server-side

    def validate(self, attrs):
        user = self.context["request"].user
        if self.instance:
            if "branch" in attrs and attrs["branch"] != self.instance.branch:
                raise serializers.ValidationError({"branch": "A room cannot be moved to another branch."})
            branch = self.instance.branch
        elif user.branch_id:
            branch = user.branch
        else:
            branch = attrs.get("branch")
            if branch is None:
                raise serializers.ValidationError({"branch": "This field is required."})
        number = attrs.get("number")
        if number and Room.objects.filter(branch=branch, number=number).exclude(
                pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError({"number": "Room number already exists in this branch."})
        attrs["branch"] = branch
        return attrs


class RoomStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Room.Status.choices)


class RoomBlockSerializer(serializers.ModelSerializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all())

    class Meta:
        model = RoomBlock
        fields = ["id", "room", "kind", "start_date", "end_date", "reason"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        if attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError({"end_date": "End date must be on or after start date."})
        return attrs

    def create(self, validated_data):
        validated_data["branch"] = validated_data["room"].branch
        return super().create(validated_data)
