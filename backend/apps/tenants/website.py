"""What the public websites show: the hotel's own pages, its rooms and photos, and the platform's contact details.

Everything here is read from what the hotel or the platform operator entered. Nothing is invented: a section or policy
nobody has written stays empty.
"""
from datetime import timedelta

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.api import PERMS, valid
from apps.core.permissions import HasTenantPermission, IsPlatformAdmin, PasswordChangeNotPending
from apps.core.scoping import TenantScopedViewSet
from apps.operations.models import Service
from apps.reservations.services import UNSELLABLE_ROOM_STATUSES, _live_allocations, cancellation_policy
from apps.rooms.models import Room, RoomBlock

from .models import HotelPhoto, PlatformPage, Tenant

CALENDAR_DAYS = 90
SHORT = ("highlights", "facilities")  # one item per line
CONTENT = ("history", "mission", "vision", "management", *SHORT, "dining", "directions", "faqs", "privacy_policy",
           "terms", "booking_policy", "checkin_policy", "guest_rules")


class WebsiteContentSerializer(serializers.Serializer):
    def get_fields(self):
        return {name: serializers.CharField(required=False, allow_blank=True, max_length=20000) for name in CONTENT}


def content_of(tenant):
    saved = tenant.settings.get("website", {})
    return {name: saved.get(name, "") for name in CONTENT}


class WebsiteContentView(APIView):
    """The words on the hotel's website. Hotel-level staff only."""
    permission_classes = PERMS
    permission_map = {"*": ("website.manage", "settings.manage")}

    def _tenant(self, request):
        if request.user.tenant_id is None or request.user.branch_id:
            raise PermissionDenied("The website is managed at hotel level.")
        return request.user.tenant

    def get(self, request):
        return Response(content_of(self._tenant(request)))

    def patch(self, request):
        tenant = self._tenant(request)
        data = valid(request, WebsiteContentSerializer)
        before = content_of(tenant)
        tenant.settings = {**tenant.settings, "website": {**before, **data}}
        tenant.save(update_fields=["settings", "updated_at"])
        changed = sorted(k for k, v in data.items() if before[k] != v)
        log_action("tenant.website_changed", request=request, tenant=tenant, resource=tenant, new={"sections": changed})
        return Response(content_of(tenant))


class HotelPhotoSerializer(serializers.ModelSerializer):
    class Meta:
        model = HotelPhoto
        fields = ["id", "image", "caption", "sort_order", "created_at"]
        read_only_fields = ["id", "created_at"]


class HotelPhotoViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin,
                        viewsets.GenericViewSet):
    serializer_class = HotelPhotoSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, HasTenantPermission]
    required_permission = {"*": "website.manage"}
    base_queryset = HotelPhoto.objects.all()
    get_queryset = TenantScopedViewSet.get_queryset

    def perform_create(self, serializer):
        if self.request.user.tenant_id is None or self.request.user.branch_id:
            raise PermissionDenied("The website is managed at hotel level.")
        serializer.save(tenant=self.request.user.tenant)

    def perform_destroy(self, photo):
        if self.request.user.branch_id:
            raise PermissionDenied("The website is managed at hotel level.")
        photo.delete()


# ------------------------------------------------------------------ public
class Public(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def hotel(self, slug):
        return get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)


def _rooms(tenant):
    return (Room.objects.filter(tenant=tenant, is_active=True, category__is_active=True, branch__is_active=True)
            .select_related("category", "branch").prefetch_related("amenities", "images")
            .order_by("category__name", "number"))


def room_card(room):
    return {"id": str(room.pk), "number": room.number, "name": room.name, "category": room.category.name, "category_id": str(room.category_id),
            "shared": room.category.is_shared, "description": room.description or room.category.description,
            "price_per_night": str(room.effective_price), "max_adults": room.max_adults,
            "max_children": room.max_children, "beds_count": room.beds_count,
            "bed_configuration": room.bed_configuration, "size_sqm": str(room.size_sqm) if room.size_sqm else None,
            "floor": room.floor, "smoking_allowed": room.smoking_allowed,
            "extra_bed_price": str(room.extra_bed_price) if room.extra_bed_available else None,
            "child_policy": room.child_policy, "amenities": [a.name for a in room.amenities.all()],
            "images": [{"url": i.image.url, "caption": i.caption} for i in room.images.all()],
            "branch": room.branch.name, "available_to_book": room.status not in UNSELLABLE_ROOM_STATUSES}


def unavailable_dates(room, first, days=CALENDAR_DAYS):
    """Nights in the window that cannot be booked. A shared room is full only when every bed is taken."""
    end = first + timedelta(days=days)
    nights = [first + timedelta(days=n) for n in range(days)]
    if room.status in UNSELLABLE_ROOM_STATUSES:
        return nights
    allocations = list(_live_allocations(first, end, timezone.now()).filter(room=room)
                       .values_list("bed_id", "check_in", "check_out"))
    blocks = list(RoomBlock.objects.filter(room=room, start_date__lt=end, end_date__gte=first)
                  .values_list("start_date", "end_date"))
    beds = set(room.beds.filter(is_active=True).values_list("pk", flat=True)) if room.category.is_shared else set()

    def full(night):
        if any(start <= night <= finish for start, finish in blocks):
            return True
        today = [bed for bed, check_in, check_out in allocations if check_in <= night < check_out]
        if None in today:
            return True
        return room.category.is_shared and beds <= set(today)

    return [n for n in nights if full(n)]


class PublicWebsiteView(Public):
    def get(self, request, slug):
        tenant = self.hotel(slug)
        photos = [{"url": p.image.url, "caption": p.caption} for p in HotelPhoto.objects.filter(tenant=tenant)]
        for room in _rooms(tenant):
            photos += [{"url": i.image.url, "caption": i.caption or f"{room.category.name}, room {room.number}"}
                       for i in room.images.all()]
        services = Service.objects.filter(tenant=tenant, is_active=True).order_by("category", "name")
        return Response({
            **content_of(tenant),
            "check_out_time": tenant.settings.get("check_out_time", "11:00"),
            "restaurant": bool(tenant.settings.get("restaurant_enabled")),
            "cancellation": {k: str(v) for k, v in cancellation_policy(tenant).items()},
            "services": [{"name": s.name, "category": s.category, "description": s.description, "price": str(s.price)}
                         for s in services],
            "photos": photos,
        })


class PublicRoomsView(Public):
    def get(self, request, slug):
        return Response([room_card(r) for r in _rooms(self.hotel(slug))])


class PublicRoomView(Public):
    def get(self, request, slug, pk):
        rooms = _rooms(self.hotel(slug))
        room = get_object_or_404(rooms, pk=pk)
        first = timezone.localdate()
        similar = [r for r in rooms if r.pk != room.pk and r.category_id == room.category_id][:3]
        similar = similar or [r for r in rooms if r.pk != room.pk][:3]
        return Response({**room_card(room), "calendar_from": first.isoformat(), "calendar_days": CALENDAR_DAYS,
                         "unavailable": [d.isoformat() for d in unavailable_dates(room, first)],
                         "similar": [room_card(r) for r in similar]})


class PublicPlatformView(Public):
    def get(self, request):
        return Response({"name": settings.PLATFORM_NAME, "contact_email": settings.PLATFORM_CONTACT_EMAIL,
                         "contact_phone": settings.PLATFORM_CONTACT_PHONE, "whatsapp": settings.PLATFORM_WHATSAPP,
                         "pricing": settings.PLATFORM_PRICING_TEXT})


class PlatformPageSerializer(serializers.Serializer):
    key = serializers.CharField(read_only=True)
    body = serializers.CharField(allow_blank=True, max_length=60000)
    updated_at = serializers.DateTimeField(read_only=True, allow_null=True)


def _platform_page(key):
    if key not in PlatformPage.Key.values:
        raise Http404
    page = PlatformPage.objects.filter(key=key).first()
    return {"key": key, "body": page.body if page else "", "updated_at": page.updated_at if page else None}


class PublicPlatformPageView(Public):
    def get(self, request, key):
        return Response(PlatformPageSerializer(_platform_page(key)).data)


class PlatformPageView(APIView):
    """The platform administrator writes the text; hotels cannot."""
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    def put(self, request, key):
        _platform_page(key)  # unknown keys are not created
        body = valid(request, PlatformPageSerializer)["body"].strip()
        page, _ = PlatformPage.objects.update_or_create(key=key, defaults={"body": body})
        log_action("platform.page_updated", request=request, resource=page, new={"key": key, "length": len(body)})
        return Response(PlatformPageSerializer(_platform_page(key)).data)
