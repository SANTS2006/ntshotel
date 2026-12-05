from decimal import Decimal

from django.shortcuts import get_object_or_404
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied

from apps.cashiering.views import SalePaymentSerializer
from apps.core.api import PERMS, branch_for, call, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import TenantScopedViewSet, scope_queryset
from apps.rooms.models import Room
from apps.tenants.models import Branch

from . import services
from .models import MenuItem, Order, OrderItem


class MenuItemSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"))

    class Meta:
        model = MenuItem
        fields = ["id", "category", "name", "description", "price", "image", "is_available"]
        read_only_fields = ["id"]
        validators = []

    def validate_name(self, value):
        qs = MenuItem.objects.filter(tenant=self.context["request"].user.tenant, name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A menu item with this name already exists.")
        return value


class OrderItemSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="item.name", read_only=True)

    class Meta:
        model = OrderItem
        fields = ["name", "quantity", "unit_price", "notes"]


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    settlement = serializers.CharField(read_only=True)
    payments = SalePaymentSerializer(source="ledger", many=True, read_only=True)

    class Meta:
        model = Order
        fields = ["id", "status", "settlement", "table", "room", "notes", "total", "payments", "items", "created_at"]


class LineInput(serializers.Serializer):
    item = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=100)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=150, default="")


class OrderInput(serializers.Serializer):
    items = LineInput(many=True, allow_empty=False, max_length=50)
    room = TenantPrimaryKeyField(queryset=Room.objects.all(), required=False)
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    table = serializers.CharField(required=False, allow_blank=True, max_length=30, default="")
    notes = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")


class StatusInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=Order.Status.choices)


class PayInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=["cash", "mobile_money", "card", "bank_transfer"])
    reference = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")


class MenuViewSet(TenantScopedViewSet):
    base_queryset = MenuItem.objects.all().order_by("category", "name")
    serializer_class = MenuItemSerializer
    permission_classes = PERMS
    permission_map = {"list": ("orders.manage", "restaurant.manage"), "retrieve": ("orders.manage", "restaurant.manage"),
                      "*": ("restaurant.manage",)}

    def _hotel_level(self):
        if self.request.user.branch_id or self.request.user.tenant_id is None:
            raise PermissionDenied("The menu is managed at hotel level.")

    def perform_create(self, serializer):
        self._hotel_level()
        serializer.save(tenant=self.request.user.tenant)

    def perform_update(self, serializer):
        self._hotel_level()
        serializer.save()

    def perform_destroy(self, instance):
        self._hotel_level()
        instance.is_available = False
        instance.save(update_fields=["is_available", "updated_at"])


class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = OrderSerializer
    permission_classes = PERMS
    permission_map = {"pay": ("payments.record_cash",), "*": ("orders.manage", "restaurant.manage", "payments.record_cash")}

    def get_queryset(self):
        qs = scope_queryset(Order.objects.prefetch_related("items__item", "ledger").order_by("-created_at"), self.request.user)
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    def create(self, request):
        d = valid(request, OrderInput)
        room = d.get("room")
        branch = branch_for(request.user, d.get("branch"), room.branch if room else None)
        tenant = request.user.tenant
        lines = [(get_object_or_404(MenuItem, pk=i["item"], tenant=tenant), i["quantity"], i["notes"]) for i in d["items"]]
        return call(OrderSerializer, services.place_order, status=201, tenant=tenant, branch=branch, lines=lines,
                    user=request.user, room=room, table=d["table"], notes=d["notes"], request=request)

    @action(detail=True, methods=["post"], url_path="set-status")
    def set_status(self, request, pk=None):
        d = valid(request, StatusInput)
        return call(OrderSerializer, services.set_status, self.get_object(), d["status"], user=request.user, request=request)

    @action(detail=True, methods=["post"], url_path="charge-to-room")
    def charge_to_room(self, request, pk=None):
        return call(OrderSerializer, services.charge_to_room, self.get_object(), user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        d = valid(request, PayInput)
        return call(OrderSerializer, services.pay_order, self.get_object(), user=request.user, request=request, **d)
