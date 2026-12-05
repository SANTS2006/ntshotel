from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import PERMS, branch_for, call, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import scope_queryset
from apps.tenants.models import Branch

from . import ledger, services
from .models import CashierShift, CashMovement, SalePayment
from .pdf import sale_receipt_pdf

MONEY = {"max_digits": 12, "decimal_places": 2}


class MovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = CashMovement
        fields = ["kind", "amount", "reason", "created_at"]


class ShiftSerializer(serializers.ModelSerializer):
    cashier = serializers.CharField(source="cashier.email", read_only=True)
    movements = MovementSerializer(many=True, read_only=True)
    live_totals = serializers.SerializerMethodField()

    class Meta:
        model = CashierShift
        fields = ["id", "cashier", "branch", "status", "opening_balance", "cash_received", "expected_balance",
                  "actual_balance", "discrepancy", "notes", "created_at", "closed_at", "approved_at", "movements", "live_totals"]

    def get_live_totals(self, shift):
        return {k: str(v) for k, v in services.totals(shift).items()} if shift.status == "open" else None


class OpenSerializer(serializers.Serializer):
    opening_balance = serializers.DecimalField(**MONEY, min_value=Decimal("0"))
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)


class MovementInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["expense"])  # refunds are recorded against the booking or sale
    amount = serializers.DecimalField(**MONEY, min_value=Decimal("0.01"))
    reason = serializers.CharField(max_length=300)


class CloseSerializer(serializers.Serializer):
    actual_balance = serializers.DecimalField(**MONEY, min_value=Decimal("0"))
    notes = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class ShiftViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = ShiftSerializer
    permission_classes = PERMS
    permission_map = {"approve": ("payments.view_all",), "create": ("shifts.manage",), "movements": ("shifts.manage",),
                      "close": ("shifts.manage",), "*": ("shifts.manage", "payments.view_all")}

    def get_queryset(self):
        u = self.request.user
        qs = scope_queryset(CashierShift.objects.select_related("cashier", "tenant", "branch")
                            .prefetch_related("movements").order_by("-created_at"), u)
        return qs if u.has_role_permission("payments.view_all") else qs.filter(cashier=u)

    def create(self, request):
        d = valid(request, OpenSerializer)
        return call(ShiftSerializer, services.open_shift, status=201, user=request.user,
                    branch=branch_for(request.user, d.get("branch")), opening_balance=d["opening_balance"], request=request)

    @action(detail=True, methods=["post"])
    def movements(self, request, pk=None):
        d = valid(request, MovementInput)
        return call(ShiftSerializer, services.add_movement, self.get_object(), user=request.user, request=request, **d)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        d = valid(request, CloseSerializer)
        return call(ShiftSerializer, services.close_shift, self.get_object(), user=request.user, request=request, **d)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        if request.user.is_platform_admin:
            return Response(status=403)
        return call(ShiftSerializer, services.approve_shift, self.get_object(), user=request.user, request=request)


class SalePaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalePayment
        fields = ["id", "number", "entry", "original", "order", "event", "amount", "currency", "method", "reference",
                  "reason", "created_at"]


class ReverseInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class RefundInput(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY, min_value=Decimal("0.01"))
    reason = serializers.CharField(max_length=300)
    method = serializers.ChoiceField(choices=["cash", "mobile_money", "card", "bank_transfer"], required=False, default="")
    reference = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")


class SalePaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Restaurant and event money: receipts, reversals and refunds."""
    serializer_class = SalePaymentSerializer
    permission_classes = PERMS
    permission_map = {"reverse": ("payments.refund",), "refund": ("payments.refund",),
                      "*": ("payments.view_all", "payments.view_own", "payments.record_cash", "restaurant.manage",
                            "events.manage")}

    def get_queryset(self):
        u = self.request.user
        qs = scope_queryset(SalePayment.objects.select_related("tenant", "branch", "order", "event", "original")
                            .order_by("-created_at"), u)
        if u.has_role_permission("payments.view_all") or u.has_role_permission("payments.refund"):
            return qs
        mine = Q(recorded_by=u)
        if u.has_role_permission("events.manage"):
            mine |= Q(event__isnull=False)
        if u.has_role_permission("restaurant.manage"):
            mine |= Q(order__isnull=False)
        return qs.filter(mine)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        d = valid(request, ReverseInput)
        return call(SalePaymentSerializer, ledger.reverse, self.get_object(), status=201, user=request.user,
                    request=request, **d)

    @action(detail=True, methods=["post"])
    def refund(self, request, pk=None):
        d = valid(request, RefundInput)
        return call(SalePaymentSerializer, ledger.refund, self.get_object(), status=201, user=request.user,
                    request=request, **d)

    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        entry = self.get_object()
        response = HttpResponse(sale_receipt_pdf(entry), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{entry.number}.pdf"'
        response["Cache-Control"] = "no-store"
        return response
