from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.audit_logs.service import log_action
from apps.core.api import PERMS, error, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import scope_queryset
from apps.reservations.services import BookingError
from apps.tenants.models import Branch

from .models import Expense, FixedAsset


class ExpenseSerializer(serializers.ModelSerializer):
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False, allow_null=True)

    class Meta:
        model = Expense
        fields = ["id", "branch", "category", "description", "amount", "incurred_on", "voided_at", "void_reason", "created_at"]
        read_only_fields = ["id", "voided_at", "void_reason", "created_at"]

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Must be positive.")
        return value


class VoidInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class ExpenseViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = ExpenseSerializer
    permission_classes = PERMS
    permission_map = {"*": ("accounting.view",)}

    def get_queryset(self):
        return scope_queryset(Expense.objects.order_by("-incurred_on", "-created_at"), self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        if user.tenant_id is None:
            raise PermissionDenied("Use a hotel account.")
        extra = {"tenant": user.tenant, "recorded_by": user}
        if user.branch_id:
            extra["branch"] = user.branch
        expense = serializer.save(**extra)
        log_action("expense.recorded", request=self.request, branch=expense.branch, resource=expense,
                   new={"amount": str(expense.amount), "category": expense.category})

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        expense = self.get_object()
        reason = valid(request, VoidInput)["reason"]
        with transaction.atomic():
            expense = Expense.objects.select_for_update().get(pk=expense.pk)
            if expense.voided_at:
                return error(BookingError("This expense is already voided."))
            expense.voided_at, expense.voided_by, expense.void_reason = timezone.now(), request.user, reason
            expense.save(update_fields=["voided_at", "voided_by", "void_reason", "updated_at"])
            log_action("expense.voided", request=request, branch=expense.branch, resource=expense, new={"reason": reason})
        return Response(ExpenseSerializer(expense).data)


class AssetSerializer(serializers.ModelSerializer):
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False, allow_null=True)
    book_value = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = FixedAsset
        fields = ["id", "branch", "name", "category", "cost", "salvage_value", "acquired_on", "useful_life_months",
                  "book_value", "disposed_on", "disposal_proceeds", "disposal_reason", "created_at"]
        read_only_fields = ["id", "disposed_on", "disposal_proceeds", "disposal_reason", "created_at"]

    def validate(self, data):
        if data["cost"] <= 0:
            raise serializers.ValidationError({"cost": "Must be positive."})
        if not 0 <= data.get("salvage_value", 0) < data["cost"]:
            raise serializers.ValidationError({"salvage_value": "Must be zero or more, and less than the cost."})
        if not 1 <= data["useful_life_months"] <= 1200:
            raise serializers.ValidationError({"useful_life_months": "Between 1 and 1200 months."})
        return data


class DisposeInput(serializers.Serializer):
    disposed_on = serializers.DateField()
    proceeds = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), default=Decimal("0"))
    reason = serializers.CharField(max_length=300)


class AssetViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = AssetSerializer
    permission_classes = PERMS
    permission_map = {"*": ("accounting.view",)}

    def get_queryset(self):
        return scope_queryset(FixedAsset.objects.order_by("-acquired_on", "-created_at"), self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        if user.tenant_id is None:
            raise PermissionDenied("Use a hotel account.")
        extra = {"tenant": user.tenant, "recorded_by": user}
        if user.branch_id:
            extra["branch"] = user.branch
        asset = serializer.save(**extra)
        log_action("asset.recorded", request=self.request, branch=asset.branch, resource=asset,
                   new={"name": asset.name, "cost": str(asset.cost)})

    @action(detail=True, methods=["post"])
    def dispose(self, request, pk=None):
        asset = self.get_object()
        d = valid(request, DisposeInput)
        with transaction.atomic():
            asset = FixedAsset.objects.select_for_update().get(pk=asset.pk)
            if asset.disposed_on:
                return error(BookingError("This asset is already disposed of."))
            if not asset.acquired_on <= d["disposed_on"] <= timezone.localdate():
                return error(BookingError("The disposal date must be between the purchase date and today."))
            asset.disposed_on, asset.disposal_proceeds = d["disposed_on"], d["proceeds"]
            asset.disposal_reason = d["reason"]
            asset.save(update_fields=["disposed_on", "disposal_proceeds", "disposal_reason", "updated_at"])
            log_action("asset.disposed", request=request, branch=asset.branch, resource=asset,
                       new={"proceeds": str(d["proceeds"]), "reason": d["reason"]})
        return Response(AssetSerializer(asset).data)
