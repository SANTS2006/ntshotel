from decimal import Decimal

from django.db.models import F
from django.shortcuts import get_object_or_404
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.core.api import PERMS, branch_for, call, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import TenantScopedViewSet, scope_queryset
from apps.tenants.models import Branch

from . import services
from .models import InventoryItem, PurchaseLine, PurchaseOrder, StockMovement, Supplier

QTY = {"max_digits": 12, "decimal_places": 2}
ANY = ("inventory.manage", "inventory.request", "accounting.view")
MANAGE = ("inventory.manage",)


class SupplierSerializer(serializers.ModelSerializer):
    balance = serializers.SerializerMethodField()

    class Meta:
        model = Supplier
        fields = ["id", "name", "category", "contact_name", "phone", "email", "is_active", "balance"]
        read_only_fields = ["id"]
        validators = []

    def validate_name(self, value):
        qs = Supplier.objects.filter(tenant_id=self.context["request"].user.tenant_id, name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A supplier with this name already exists.")
        return value

    def get_balance(self, supplier):
        """Amount owed, limited to the orders this user is allowed to see."""
        user = self.context["request"].user
        if not (user.has_role_permission("inventory.manage") or user.has_role_permission("accounting.view")):
            return None
        orders = scope_queryset(supplier.orders.all(), user).prefetch_related("lines", "payments")
        return str(sum((o.outstanding for o in orders), Decimal("0.00")))


class SupplierViewSet(TenantScopedViewSet):
    base_queryset = Supplier.objects.all().order_by("name")
    serializer_class = SupplierSerializer
    permission_classes = PERMS
    permission_map = {"list": ANY, "retrieve": ANY, "*": MANAGE}

    def perform_create(self, serializer):
        if self.request.user.tenant_id is None:
            raise PermissionDenied("Use a hotel account.")
        serializer.save(tenant=self.request.user.tenant)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])


class ItemSerializer(serializers.ModelSerializer):
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    low_stock = serializers.SerializerMethodField()

    class Meta:
        model = InventoryItem
        fields = ["id", "branch", "name", "category", "unit", "quantity", "min_level", "is_active", "low_stock"]
        read_only_fields = ["id", "quantity"]
        validators = []

    def get_low_stock(self, item):
        return item.quantity <= item.min_level


class MovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockMovement
        fields = ["kind", "change", "balance_after", "reason", "purchase_order", "created_at"]


class MovementInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["received", "issued", "damaged", "expired", "adjustment"])
    quantity = serializers.DecimalField(**QTY)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")


class ItemViewSet(TenantScopedViewSet):
    base_queryset = InventoryItem.objects.all().order_by("name")
    serializer_class = ItemSerializer
    permission_classes = PERMS
    permission_map = {"list": ANY, "retrieve": ANY, "*": MANAGE}

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("low_stock") == "true":
            qs = qs.filter(quantity__lte=F("min_level"))
        return qs

    def _unique(self, branch, name, exclude=None):
        if InventoryItem.objects.filter(branch=branch, name__iexact=name).exclude(pk=exclude).exists():
            raise serializers.ValidationError({"name": "This item already exists in the branch."})

    def perform_create(self, serializer):
        d = serializer.validated_data
        branch = branch_for(self.request.user, d.get("branch"))
        self._unique(branch, d["name"])
        serializer.save(tenant=self.request.user.tenant, branch=branch)

    def perform_update(self, serializer):
        item = serializer.instance
        self._unique(item.branch, serializer.validated_data.get("name", item.name), item.pk)
        serializer.save(branch=item.branch)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])

    @action(detail=True, methods=["get", "post"])
    def movements(self, request, pk=None):
        item = self.get_object()
        if request.method == "GET":
            return Response(MovementSerializer(item.movements.order_by("-created_at")[:200], many=True).data)
        d = valid(request, MovementInput)
        return call(ItemSerializer, services.move_stock, item, d["kind"], d["quantity"], reason=d["reason"],
                    user=request.user, request=request)


class LineSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="item.name", read_only=True)

    class Meta:
        model = PurchaseLine
        fields = ["id", "item", "name", "quantity", "unit_cost", "received_quantity"]


class OrderSerializer(serializers.ModelSerializer):
    lines = LineSerializer(many=True, read_only=True)
    total = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    paid = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    outstanding = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = ["id", "supplier", "branch", "status", "notes", "invoice_number", "lines", "total", "paid", "outstanding", "created_at"]


class LineInput(serializers.Serializer):
    item = serializers.UUIDField()
    quantity = serializers.DecimalField(**QTY, min_value=Decimal("0.01"))
    unit_cost = serializers.DecimalField(**QTY, min_value=Decimal("0"))


class OrderInput(serializers.Serializer):
    supplier = TenantPrimaryKeyField(queryset=Supplier.objects.all())
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    lines = LineInput(many=True, allow_empty=False, max_length=100)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class ReceiveLine(serializers.Serializer):
    line = serializers.UUIDField()
    quantity = serializers.DecimalField(**QTY, min_value=Decimal("0.01"))


class ReceiveInput(serializers.Serializer):
    lines = ReceiveLine(many=True, allow_empty=False, max_length=100)
    invoice_number = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")


class DecisionInput(serializers.Serializer):
    approve = serializers.BooleanField()


class PayInput(serializers.Serializer):
    amount = serializers.DecimalField(**QTY, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=["cash", "mobile_money", "card", "bank_transfer"])
    reference = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")


class PurchaseViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = OrderSerializer
    permission_classes = PERMS
    permission_map = {"decide": MANAGE, "receive": MANAGE, "pay": ("accounting.view",),
                      "create": ("inventory.manage", "inventory.request"), "*": ANY}

    def get_queryset(self):
        user = self.request.user
        qs = scope_queryset(PurchaseOrder.objects.prefetch_related("lines__item", "payments").order_by("-created_at"), user)
        if not (user.has_role_permission("inventory.manage") or user.has_role_permission("accounting.view")):
            qs = qs.filter(requested_by=user)
        return qs

    def _fresh(self, fn, *args, status=200, **kwargs):
        return call(OrderSerializer, lambda: self.get_queryset().get(pk=fn(*args, **kwargs).pk), status=status)

    def create(self, request):
        d = valid(request, OrderInput)
        branch = branch_for(request.user, d.get("branch"))
        items = scope_queryset(InventoryItem.objects.all(), request.user)
        lines = [(get_object_or_404(items, pk=row["item"]), row["quantity"], row["unit_cost"]) for row in d["lines"]]
        return self._fresh(services.request_purchase, status=201, supplier=d["supplier"], branch=branch, lines=lines,
                           user=request.user, notes=d["notes"], request=request)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        d = valid(request, DecisionInput)
        return self._fresh(services.decide_purchase, self.get_object(), d["approve"], user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        d = valid(request, ReceiveInput)
        received = {row["line"]: row["quantity"] for row in d["lines"]}
        return self._fresh(services.receive_goods, self.get_object(), received, user=request.user,
                           invoice_number=d["invoice_number"], request=request)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        d = valid(request, PayInput)
        return self._fresh(services.pay_supplier, self.get_object(), user=request.user, request=request, **d)
