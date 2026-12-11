from apps.core.phone import PhoneField
from rest_framework import serializers

from .models import Branch, Department, Plan, Tenant


class TenantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tenant
        fields = ["id", "name", "slug", "category", "description", "logo", "primary_color", "secondary_color",
                  "country", "city", "address", "currency", "timezone", "contact_email", "contact_phone",
                  "whatsapp_number", "status", "settings", "created_at", "deleted_at"]
        read_only_fields = ["id", "slug", "status", "created_at", "deleted_at"]  # slug/status change via dedicated actions


class TenantOnboardSerializer(TenantSerializer):
    admin_name = serializers.CharField(write_only=True, max_length=200)
    admin_email = serializers.EmailField(write_only=True)
    admin_phone = PhoneField(write_only=True, required=False, allow_blank=True, max_length=30)
    slug = serializers.SlugField(required=False, max_length=63)
    plan = serializers.SlugRelatedField(slug_field="code", queryset=Plan.objects.filter(is_active=True, archived_at__isnull=True), write_only=True, required=False)

    class Meta(TenantSerializer.Meta):
        fields = TenantSerializer.Meta.fields + ["admin_name", "admin_email", "admin_phone", "plan"]
        read_only_fields = ["id", "status", "created_at", "deleted_at"]


class PublicTenantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tenant
        fields = ["name", "slug", "category", "description", "logo", "primary_color", "secondary_color",
                  "country", "city", "address", "currency", "contact_email", "contact_phone", "whatsapp_number"]


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "name", "code", "address", "city", "phone", "email", "operating_hours", "is_active", "is_main"]
        read_only_fields = ["id", "is_main"]

    def validate_code(self, value):
        tenant = self.context["request"].user.tenant
        qs = Branch.objects.filter(tenant=tenant, code__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Branch code already exists.")
        return value.upper()


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "name"]
        read_only_fields = ["id"]


class PaymentAccountInput(serializers.Serializer):
    financial_account_id = serializers.RegexField(r"^[A-Za-z0-9_-]{0,100}$", required=False, default="",
                                                  allow_blank=True)
    payouts_enabled = serializers.BooleanField(required=False, default=False)
    withdrawals_enabled = serializers.BooleanField(required=False, default=False)
