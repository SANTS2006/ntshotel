from rest_framework import serializers

from apps.accounts.avatars import avatar_url
from apps.core.fields import TenantPrimaryKeyField
from apps.marketing.models import CorporateAccount
from apps.rooms.models import Bed, Room
from apps.tenants.models import Branch

from . import payment_options
from .models import BookingActivity, Guest, Reservation, ReservationRoom


class GuestSerializer(serializers.ModelSerializer):
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    avatar = serializers.SerializerMethodField()  # from the guest's own account, when they have one

    def get_avatar(self, guest) -> str | None:
        return avatar_url(guest.user) if guest.user_id else None

    class Meta:
        model = Guest
        fields = ["id", "branch", "full_name", "avatar", "email", "phone", "nationality", "id_type", "id_number", "address",
                  "emergency_contact", "preferences", "notes", "is_vip"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        user = self.context["request"].user
        if self.instance:
            attrs.pop("branch", None)  # guests never change branch
        elif user.branch_id:
            attrs["branch"] = user.branch
        elif "branch" not in attrs:
            attrs["branch"] = Branch.objects.filter(tenant=user.tenant, is_main=True).first()
        return attrs


class AllocationSerializer(serializers.ModelSerializer):
    room_number = serializers.CharField(source="room.number", read_only=True)
    bed_label = serializers.CharField(source="bed.label", read_only=True, default=None)

    class Meta:
        model = ReservationRoom
        fields = ["id", "room", "room_number", "bed", "bed_label", "check_in", "check_out", "price_per_night", "is_active"]


class ActivitySerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.email", read_only=True, default=None)

    class Meta:
        model = BookingActivity
        fields = ["action", "from_status", "to_status", "user", "note", "created_at"]


class ReservationSerializer(serializers.ModelSerializer):
    guest_name = serializers.CharField(source="guest.full_name", read_only=True)
    guest_avatar = serializers.SerializerMethodField()

    def get_guest_avatar(self, reservation) -> str | None:
        guest = reservation.guest
        return avatar_url(guest.user) if guest.user_id else None
    allocations = AllocationSerializer(many=True, read_only=True)
    nights = serializers.IntegerField(read_only=True)
    balance = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = Reservation
        fields = ["id", "reference", "group", "branch", "guest", "guest_name", "guest_avatar", "status", "source", "check_in", "check_out", "nights",
                  "adults", "children", "currency", "subtotal", "tax_amount", "discount_amount", "total", "amount_paid",
                  "package", "package_amount", "corporate_account", "cancellation_fee", "cancelled_at",
                  "balance", "hold_expires_at", "payment_option", "special_requests", "allocations", "created_at"]
        read_only_fields = fields


class RoomItemSerializer(serializers.Serializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all())
    bed = TenantPrimaryKeyField(queryset=Bed.objects.all(), required=False, allow_null=True)


class ReservationCreateSerializer(serializers.Serializer):
    """Staff (walk-in / phone) reservation. Prices, status and totals are computed server-side."""
    guest = TenantPrimaryKeyField(queryset=Guest.objects.all())
    items = RoomItemSerializer(many=True, allow_empty=False)
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    adults = serializers.IntegerField(min_value=1, max_value=50)
    children = serializers.IntegerField(min_value=0, max_value=50, default=0)
    source = serializers.ChoiceField(choices=[("walk_in", "walk_in"), ("phone", "phone")], default="walk_in")
    special_requests = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    promo_code = serializers.CharField(required=False, allow_blank=True, max_length=30)
    package = serializers.UUIDField(required=False)
    corporate_account = TenantPrimaryKeyField(queryset=CorporateAccount.objects.all(), required=False, allow_null=True)


class ChangeSerializer(serializers.Serializer):
    """Anything left out stays as it is."""
    check_in = serializers.DateField(required=False)
    check_out = serializers.DateField(required=False)
    adults = serializers.IntegerField(min_value=1, max_value=50, required=False)
    children = serializers.IntegerField(min_value=0, max_value=50, required=False)
    expected_total = serializers.DecimalField(max_digits=12, decimal_places=2, required=False,
                                              help_text="The new total shown to the user; refused if it moved.")


class GuestChangeSerializer(ChangeSerializer):
    expected_total = serializers.DecimalField(max_digits=12, decimal_places=2,
                                              help_text="The new total shown to the guest; refused if it moved.")


class SwapRoomSerializer(serializers.Serializer):
    allocation = serializers.UUIDField()
    room = TenantPrimaryKeyField(queryset=Room.objects.all())
    bed = serializers.UUIDField(required=False, allow_null=True)


class OnlineBookingSerializer(ReservationCreateSerializer):
    """Customer booking: guest is derived from the authenticated account, never supplied."""
    guest = None
    source = None
    corporate_account = None  # negotiated rates are for staff to apply
    # what the guest was shown and agreed to; see terms.py
    accept_terms = serializers.BooleanField()
    payment_option = serializers.ChoiceField(choices=list(payment_options.LABELS), required=False,
                                             help_text="Left out: the first one the hotel offers.")
    terms_version = serializers.CharField(max_length=64)
    expected_total = serializers.DecimalField(max_digits=12, decimal_places=2)

    def validate_accept_terms(self, value):
        if not value:
            raise serializers.ValidationError("Accept the booking terms to continue.")
        return value


class QuoteSerializer(ReservationCreateSerializer):
    """The same choices as a booking, priced without making it."""
    guest = None
    source = None
    corporate_account = None
    adults = serializers.IntegerField(min_value=1, max_value=50, default=1)
    special_requests = None
    payment_option = serializers.ChoiceField(choices=list(payment_options.LABELS), required=False)


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=300)
    waive_fee = serializers.BooleanField(default=False)


class AvailabilityQuerySerializer(serializers.Serializer):
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    adults = serializers.IntegerField(min_value=1, max_value=50, default=1)
    children = serializers.IntegerField(min_value=0, max_value=50, default=0)
    category = serializers.UUIDField(required=False)
    branch = serializers.UUIDField(required=False)
