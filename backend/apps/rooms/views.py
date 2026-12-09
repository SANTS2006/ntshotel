from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.audit_logs.service import log_action
from apps.core.permissions import HasTenantPermission, PasswordChangeNotPending
from apps.core.scoping import TenantScopedViewSet

from .models import Amenity, Bed, Room, RoomBlock, RoomCategory, RoomImage
from .serializers import (AmenitySerializer, BedSerializer, RoomBlockSerializer, RoomCategorySerializer,
                          RoomImageSerializer, RoomSerializer, RoomStatusSerializer)

PERMS = [IsAuthenticated, PasswordChangeNotPending, HasTenantPermission]
READ_VIEW = {"list": "rooms.view", "retrieve": "rooms.view", "*": "rooms.manage"}


class SoftDeleteMixin:
    """DELETE deactivates instead of removing (rooms/categories are referenced by history)."""

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        log_action(f"{type(instance).__name__.lower()}.deactivated", request=self.request, resource=instance)


class AmenityViewSet(TenantScopedViewSet):
    base_queryset = Amenity.objects.all().order_by("name")
    serializer_class = AmenitySerializer
    permission_classes = PERMS
    required_permission = READ_VIEW


class RoomCategoryViewSet(SoftDeleteMixin, TenantScopedViewSet):
    base_queryset = RoomCategory.objects.all().order_by("name")
    serializer_class = RoomCategorySerializer
    permission_classes = PERMS
    required_permission = READ_VIEW


class RoomViewSet(SoftDeleteMixin, TenantScopedViewSet):
    base_queryset = Room.objects.select_related("category", "branch").prefetch_related("amenities", "images").order_by("number")
    serializer_class = RoomSerializer
    permission_classes = PERMS
    required_permission = {**READ_VIEW, "set_status": "rooms.set_status", "images": "rooms.manage"}
    filterset_fields = ("status", "category", "branch")

    def perform_create(self, serializer):
        from apps.tenants.billing import check_limit
        check_limit(self.request.user.tenant, "rooms")
        super().perform_create(serializer)

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params
        for key in ("status", "category", "branch"):
            if p.get(key):
                qs = qs.filter(**{f"{key}_id" if key != "status" else key: p[key]})
        return qs

    @action(detail=True, methods=["post"], url_path="set-status")
    def set_status(self, request, pk=None):
        room = self.get_object()
        s = RoomStatusSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        old = room.status
        room.status = s.validated_data["status"]
        room.save(update_fields=["status", "updated_at"])
        log_action("room.status_changed", request=request, branch=room.branch, resource=room,
                   previous={"status": old}, new={"status": room.status})
        return Response(RoomSerializer(room, context={"request": request}).data)

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser, FormParser])
    def images(self, request, pk=None):
        room = self.get_object()
        ser = RoomImageSerializer(data=request.data, context={"request": request})
        ser.is_valid(raise_exception=True)
        ser.save(room=room, tenant=room.tenant)
        return Response(ser.data, status=status.HTTP_201_CREATED)


class BedViewSet(TenantScopedViewSet):
    base_queryset = Bed.objects.select_related("room").order_by("room__number", "label")
    serializer_class = BedSerializer
    permission_classes = PERMS
    required_permission = READ_VIEW


class RoomBlockViewSet(TenantScopedViewSet):
    base_queryset = RoomBlock.objects.select_related("room").order_by("-start_date")
    serializer_class = RoomBlockSerializer
    permission_classes = PERMS
    required_permission = {"list": "rooms.view", "retrieve": "rooms.view", "*": "rooms.set_status"}
