"""A hotel's own branding and operating settings. The tenant is always the signed-in user's; only the listed fields
and setting keys can be changed (platform-controlled values such as the payment account are not exposed)."""
from decimal import Decimal

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.api import PERMS
from apps.hr.rota import parse_rest_days
from apps.reservations import payment_options

from .models import Tenant

PERCENT = {"max_digits": 5, "decimal_places": 2, "min_value": Decimal("0"), "max_value": Decimal("100")}
PROFILE = ["name", "description", "logo", "primary_color", "secondary_color", "currency", "address", "city", "contact_email",
           "contact_phone", "whatsapp_number"]
OPTIONS = {"tax_rate_percent": "0", "income_tax_rate_percent": "0", "deposit_percent": "100", "late_checkout_fee": "0",
           "check_out_time": "11:00", "early_checkin": False, "housekeeping_inspection_required": True,
           "restaurant_enabled": False, "online_payments_enabled": False, "google_staff_login": False,
           "annual_leave_days": 0, "sick_leave_days": 0, "leave_rest_days": "sat,sun",
           "tax_registration_number": "", "invoice_prefix": "INV", "notify_sms": False, "notify_whatsapp": False, "check_in_time": "14:00",
           "reminder_days_before": 2, "check_in_reminder": True, "check_out_reminder": True,
           "guest_data_retention_months": 0, "guest_changes_enabled": True,
           "booking_payment_options": [], "non_refundable_discount_percent": "0"}


class HotelSettingsSerializer(serializers.ModelSerializer):
    tax_rate_percent = serializers.DecimalField(required=False, **PERCENT)
    income_tax_rate_percent = serializers.DecimalField(required=False, help_text="Only used to estimate tax in P&L",
                                                       **PERCENT)
    deposit_percent = serializers.DecimalField(required=False, **{**PERCENT, "min_value": Decimal("1")})
    late_checkout_fee = serializers.DecimalField(required=False, max_digits=12, decimal_places=2, min_value=Decimal("0"))
    check_out_time = serializers.RegexField(r"^([01]\d|2[0-3]):[0-5]\d$", required=False)
    early_checkin = serializers.BooleanField(required=False)
    housekeeping_inspection_required = serializers.BooleanField(required=False)
    restaurant_enabled = serializers.BooleanField(required=False)
    online_payments_enabled = serializers.BooleanField(required=False)
    google_staff_login = serializers.BooleanField(required=False)
    annual_leave_days = serializers.IntegerField(required=False, min_value=0, max_value=366, help_text="0 = no limit")
    sick_leave_days = serializers.IntegerField(required=False, min_value=0, max_value=366, help_text="0 = no limit")
    leave_rest_days = serializers.CharField(required=False, max_length=40, help_text="e.g. sat,sun - or none")
    tax_registration_number = serializers.CharField(required=False, allow_blank=True, max_length=50)
    invoice_prefix = serializers.RegexField(r"^[A-Za-z0-9-]{1,10}$", required=False)
    check_in_time = serializers.RegexField(r"^([01]\d|2[0-3]):[0-5]\d$", required=False)
    reminder_days_before = serializers.IntegerField(required=False, min_value=0, max_value=30, help_text="0 = no reminder")
    check_in_reminder = serializers.BooleanField(required=False)
    guest_data_retention_months = serializers.IntegerField(required=False, min_value=0, max_value=240,
                                                           help_text="0 = keep; otherwise 6 or more")

    def validate_guest_data_retention_months(self, value):
        if value and value < 6:
            raise serializers.ValidationError("Use 0 to keep guest details, or at least 6 months.")
        return value
    check_out_reminder = serializers.BooleanField(required=False)
    guest_changes_enabled = serializers.BooleanField(required=False)
    booking_payment_options = serializers.ListField(
        child=serializers.ChoiceField(choices=list(payment_options.LABELS)), required=False,
        help_text="What guests may choose online. Empty: pay online, in full or the deposit percentage.")
    non_refundable_discount_percent = serializers.DecimalField(
        required=False, **{**PERCENT, "max_value": Decimal("90")})

    def validate(self, attrs):
        if not {"booking_payment_options", "online_payments_enabled", "deposit_percent"} & set(attrs):
            return attrs
        after = {**OPTIONS, **self.instance.settings, **attrs}
        chosen = after["booking_payment_options"]
        if any(o != payment_options.PAY_AT_HOTEL for o in chosen) and not after["online_payments_enabled"]:
            raise serializers.ValidationError(
                {"booking_payment_options": "Paying before the stay needs online payments to be switched on."})
        if payment_options.DEPOSIT in chosen and Decimal(str(after["deposit_percent"])) >= 100:
            raise serializers.ValidationError(
                {"booking_payment_options": "Set the deposit percentage below 100 to offer a deposit."})
        return attrs
    notify_sms = serializers.BooleanField(required=False, help_text="Brevo charges for each message")
    notify_whatsapp = serializers.BooleanField(required=False, help_text="Brevo charges for each message")

    class Meta:
        model = Tenant
        fields = PROFILE + list(OPTIONS)

    def validate_currency(self, value):
        from apps.payments.models import Payment
        tenant = self.instance
        if tenant and value != tenant.currency and Payment.objects.filter(tenant=tenant).exists():
            raise serializers.ValidationError("The currency cannot change once payments have been recorded, "
                                              "because every record keeps the currency it was made in.")
        return value

    def validate_leave_rest_days(self, value):
        try:
            return parse_rest_days(value) or "none"
        except ValueError as e:
            raise serializers.ValidationError(str(e)) from e

    def to_representation(self, tenant):
        data = {}
        for name in PROFILE:
            value = getattr(tenant, name)
            data[name] = (value.url if value else None) if name == "logo" else value
        data.update({key: tenant.settings.get(key, default) for key, default in OPTIONS.items()})
        return data

    def update(self, tenant, data):
        options = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in data.items() if k in OPTIONS}
        for name in PROFILE:
            if name in data:
                setattr(tenant, name, data[name])
        tenant.settings = {**tenant.settings, **options}
        tenant.save()
        return tenant


class HotelSettingsView(APIView):
    """Hotel-level staff with settings.manage."""
    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def _tenant(self, request):
        if request.user.tenant_id is None or request.user.branch_id:
            raise PermissionDenied("Settings are managed at hotel level.")
        return request.user.tenant

    def get(self, request):
        return Response(HotelSettingsSerializer(self._tenant(request)).data)

    def patch(self, request):
        tenant = self._tenant(request)
        before = HotelSettingsSerializer(tenant).data
        ser = HotelSettingsSerializer(tenant, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        after = HotelSettingsSerializer(tenant).data
        changed = {k: after[k] for k in after if after[k] != before[k]}
        log_action("tenant.settings_changed", request=request, tenant=tenant, resource=tenant,
                   previous={k: str(before[k]) for k in changed}, new={k: str(v) for k, v in changed.items()})
        return Response(after)
