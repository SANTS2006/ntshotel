from decimal import Decimal

from django.db import transaction
from django.db.models import Avg, Count, F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.api import PERMS, error, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import TenantScopedViewSet, scope_queryset
from apps.guestcare.services import notify
from apps.operations.models import Service
from apps.reservations.models import Reservation
from apps.reservations.services import BookingError
from apps.rooms.models import RoomCategory
from apps.tenants.models import Tenant

from .models import CorporateAccount, Package, PackageItem, Promotion, RateRule, Review

SCORES = ["overall", "cleanliness", "staff", "facilities", "location"]


class PromotionSerializer(serializers.ModelSerializer):
    categories = TenantPrimaryKeyField(queryset=RoomCategory.objects.all(), many=True, required=False)
    times_used = serializers.SerializerMethodField()

    class Meta:
        model = Promotion
        fields = ["id", "name", "description", "code", "kind", "value", "valid_from", "valid_to", "min_nights",
                  "min_amount", "categories", "usage_limit", "show_on_website", "is_active", "times_used"]
        read_only_fields = ["id"]
        validators = []

    def get_times_used(self, promo):
        from .services import RELEASED
        return Reservation.objects.filter(promotion=promo).exclude(status__in=RELEASED).count()

    def validate_code(self, value):
        value = value.strip().upper()
        qs = Promotion.objects.filter(tenant_id=self.context["request"].user.tenant_id, code=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("This code is already in use.")
        return value

    def validate(self, data):
        get = lambda f: data.get(f, getattr(self.instance, f, None))  # noqa: E731
        if get("value") is not None and get("value") <= Decimal("0"):
            raise serializers.ValidationError({"value": "Must be positive."})
        if get("kind") == "percent" and get("value") > 100:
            raise serializers.ValidationError({"value": "A percentage cannot exceed 100."})
        if get("valid_from") and get("valid_to") and get("valid_to") < get("valid_from"):
            raise serializers.ValidationError({"valid_to": "Ends before it starts."})
        return data


class PromotionViewSet(TenantScopedViewSet):
    base_queryset = Promotion.objects.all().prefetch_related("categories").order_by("-valid_from")
    serializer_class = PromotionSerializer
    permission_classes = PERMS
    permission_map = {"list": ("website.manage", "reservations.manage"),
                      "retrieve": ("website.manage", "reservations.manage"), "*": ("website.manage",)}

    def _hotel_level(self):
        if self.request.user.tenant_id is None or self.request.user.branch_id:
            raise PermissionDenied("Offers are managed at hotel level.")

    def perform_create(self, serializer):
        self._hotel_level()
        serializer.save(tenant=self.request.user.tenant)

    def perform_update(self, serializer):
        self._hotel_level()
        serializer.save()

    def perform_destroy(self, instance):
        self._hotel_level()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])


class HotelLevelViewSet(TenantScopedViewSet):
    """Pricing is set for the whole hotel: readable by booking staff, changed only by hotel-level staff."""
    permission_classes = PERMS
    permission_map = {"list": ("website.manage", "reservations.manage"),
                      "retrieve": ("website.manage", "reservations.manage"), "*": ("website.manage",)}

    def _hotel_level(self):
        if self.request.user.tenant_id is None or self.request.user.branch_id:
            raise PermissionDenied("Prices are managed at hotel level.")

    def perform_create(self, serializer):
        self._hotel_level()
        obj = serializer.save(tenant=self.request.user.tenant)
        log_action("pricing.created", request=self.request, resource=obj)

    def perform_update(self, serializer):
        self._hotel_level()
        obj = serializer.save()
        log_action("pricing.updated", request=self.request, resource=obj,
                   new={k: str(v) for k, v in serializer.validated_data.items() if k != "items"})

    def perform_destroy(self, instance):
        self._hotel_level()
        instance.is_active = False  # kept: past bookings refer to it
        instance.save(update_fields=["is_active", "updated_at"])
        log_action("pricing.deactivated", request=self.request, resource=instance)


class RateRuleSerializer(serializers.ModelSerializer):
    category = TenantPrimaryKeyField(queryset=RoomCategory.objects.all(), required=False, allow_null=True)
    weekdays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), required=False)

    class Meta:
        model = RateRule
        fields = ["id", "name", "kind", "category", "start_date", "end_date", "weekdays", "adjustment", "value",
                  "min_nights", "min_occupancy_percent", "priority", "is_active"]
        read_only_fields = ["id"]

    def validate(self, data):
        get = lambda f: data.get(f, getattr(self.instance, f, None))  # noqa: E731
        start, end, weekdays = get("start_date"), get("end_date"), get("weekdays")
        if bool(start) != bool(end):
            raise serializers.ValidationError("Give both a start and an end date, or neither.")
        if start and end < start:
            raise serializers.ValidationError({"end_date": "Ends before it starts."})
        occupancy, min_nights = get("min_occupancy_percent"), get("min_nights") or 1
        if occupancy is not None and not 1 <= occupancy <= 100:
            raise serializers.ValidationError({"min_occupancy_percent": "Must be between 1 and 100."})
        if get("kind") == "occupancy" and occupancy is None:
            raise serializers.ValidationError({"min_occupancy_percent": "Required for an occupancy rule."})
        if get("kind") == "long_stay" and min_nights < 2:
            raise serializers.ValidationError({"min_nights": "A long-stay rule needs at least 2 nights."})
        if not start and not weekdays and occupancy is None and min_nights < 2:
            raise serializers.ValidationError("A rule needs dates, weekdays, a minimum stay or an occupancy level.")
        if get("adjustment") == "price" and get("value") < 0:
            raise serializers.ValidationError({"value": "A price cannot be negative."})
        if get("adjustment") == "percent" and get("value") < -100:
            raise serializers.ValidationError({"value": "Cannot reduce by more than 100%."})
        return data


class RateRuleViewSet(HotelLevelViewSet):
    base_queryset = RateRule.objects.all().order_by("-priority", "-created_at")
    serializer_class = RateRuleSerializer


class CorporateAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = CorporateAccount
        fields = ["id", "name", "contact_name", "email", "phone", "discount_percent", "is_active", "address", "tax_number"]
        read_only_fields = ["id"]
        validators = []

    def validate_name(self, value):
        qs = CorporateAccount.objects.filter(tenant_id=self.context["request"].user.tenant_id, name=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A company with this name already exists.")
        return value

    def validate_discount_percent(self, value):
        if not 0 <= value <= 100:
            raise serializers.ValidationError("Must be between 0 and 100.")
        return value


class CorporateAccountViewSet(HotelLevelViewSet):
    base_queryset = CorporateAccount.objects.all().order_by("name")
    serializer_class = CorporateAccountSerializer


class PackageItemSerializer(serializers.ModelSerializer):
    service = TenantPrimaryKeyField(queryset=Service.objects.all())

    class Meta:
        model = PackageItem
        fields = ["service", "quantity"]


class PackageSerializer(serializers.ModelSerializer):
    categories = TenantPrimaryKeyField(queryset=RoomCategory.objects.all(), many=True, required=False)
    items = PackageItemSerializer(many=True, required=False)

    class Meta:
        model = Package
        fields = ["id", "name", "description", "categories", "min_nights", "price", "room_discount_percent", "items",
                  "show_on_website", "is_active"]
        read_only_fields = ["id"]
        validators = []

    def validate_name(self, value):
        qs = Package.objects.filter(tenant_id=self.context["request"].user.tenant_id, name=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A package with this name already exists.")
        return value

    def validate(self, data):
        if data.get("price", 0) < 0:
            raise serializers.ValidationError({"price": "Cannot be negative."})
        if not 0 <= data.get("room_discount_percent", 0) <= 100:
            raise serializers.ValidationError({"room_discount_percent": "Must be between 0 and 100."})
        return data

    @transaction.atomic
    def _save(self, package, data):
        items, categories = data.pop("items", None), data.pop("categories", None)
        for field, value in data.items():
            setattr(package, field, value)
        package.save()
        if categories is not None:
            package.categories.set(categories)
        if items is not None:
            package.items.all().delete()
            PackageItem.objects.bulk_create([PackageItem(package=package, **item) for item in items])
        return package

    def create(self, validated_data):
        return self._save(Package(tenant=validated_data.pop("tenant")), validated_data)

    def update(self, instance, validated_data):
        return self._save(instance, validated_data)


class PackageViewSet(HotelLevelViewSet):
    base_queryset = Package.objects.all().prefetch_related("categories", "items").order_by("name")
    serializer_class = PackageSerializer


def _tenant(slug):
    return get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)


class PublicOffersView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        today = timezone.localdate()
        offers = Promotion.objects.filter(tenant=_tenant(slug), is_active=True, show_on_website=True,
                                          valid_from__lte=today, valid_to__gte=today)
        return Response([{"name": p.name, "description": p.description, "code": p.code, "kind": p.kind,
                          "value": str(p.value), "valid_to": p.valid_to, "min_nights": p.min_nights} for p in offers])


class PublicPackagesView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        packages = Package.objects.filter(tenant=_tenant(slug), is_active=True, show_on_website=True) \
            .prefetch_related("items__service", "categories").order_by("name")
        return Response([{"id": str(p.id), "name": p.name, "description": p.description, "price": str(p.price),
                          "room_discount_percent": str(p.room_discount_percent), "min_nights": p.min_nights,
                          "categories": [c.name for c in p.categories.all()],
                          "includes": [f"{i.quantity} x {i.service.name}" for i in p.items.all()]} for p in packages])


class ReviewInput(serializers.Serializer):
    reservation = serializers.UUIDField()
    overall = serializers.IntegerField(min_value=1, max_value=5)
    cleanliness = serializers.IntegerField(min_value=1, max_value=5)
    staff = serializers.IntegerField(min_value=1, max_value=5)
    facilities = serializers.IntegerField(min_value=1, max_value=5)
    location = serializers.IntegerField(min_value=1, max_value=5)
    text = serializers.CharField(required=False, allow_blank=True, max_length=3000, default="")


class ReviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = Review
        fields = ["id", "reservation", *SCORES, "text", "status", "response", "responded_at", "report_count", "created_at"]


class ModerationInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=["approved", "rejected"], required=False)
    response = serializers.CharField(required=False, max_length=2000)


class MyReviewsView(APIView):
    """Verified-stay reviews: only a verified customer, only their own completed stay, once."""

    def get(self, request):
        if not request.user.is_customer:
            return Response(status=403)
        return Response(ReviewSerializer(Review.objects.filter(author=request.user).order_by("-created_at"), many=True).data)

    def post(self, request):
        user = request.user
        if not (user.is_customer and user.email_verified):
            return Response(status=403)
        d = dict(valid(request, ReviewInput))
        res = get_object_or_404(Reservation, pk=d.pop("reservation"), tenant=user.tenant, guest__user=user)
        if res.status != Reservation.Status.CHECKED_OUT:
            return error(BookingError("You can review a stay after check-out."))
        review, created = Review.objects.get_or_create(
            reservation=res, defaults={**d, "tenant": res.tenant, "branch": res.branch, "author": user})
        if not created:
            return error(BookingError("You have already reviewed this stay."))
        notify(tenant=res.tenant, branch=res.branch, permission="website.manage", kind="review_submitted",
               title="New guest review awaiting moderation", body=f"{review.overall}/5")
        return Response(ReviewSerializer(review).data, status=201)


class ReviewViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Staff moderation. Review text and scores can never be edited."""
    serializer_class = ReviewSerializer
    permission_classes = PERMS
    permission_map = {"*": ("website.manage",)}

    def get_queryset(self):
        return scope_queryset(Review.objects.order_by("-created_at"), self.request.user)

    @action(detail=True, methods=["post"])
    def moderate(self, request, pk=None):
        review = self.get_object()
        d = valid(request, ModerationInput)
        previous = {"status": review.status}
        review.status = d.get("status", review.status)
        if "response" in d:
            review.response, review.responded_at = d["response"], timezone.now()
        review.save()
        log_action("review.moderated", request=request, branch=review.branch, resource=review, previous=previous,
                   new={"status": review.status})
        return Response(ReviewSerializer(review).data)


class PublicReviewsView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        approved = Review.objects.filter(tenant=_tenant(slug), status="approved")
        summary = approved.aggregate(count=Count("id"), **{s: Avg(s) for s in SCORES})
        rows = approved.select_related("author").order_by("-created_at")[:50]
        return Response({
            "summary": {k: (round(v, 1) if isinstance(v, float) else v) for k, v in summary.items()},
            "reviews": [{"id": str(r.id), "guest": (r.author.full_name.split() or ["Guest"])[0] if r.author else "Guest",
                         **{s: getattr(r, s) for s in SCORES}, "text": r.text, "response": r.response,
                         "date": r.created_at.date()} for r in rows]})


class ReportReviewView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request, slug, pk):
        review = get_object_or_404(Review, pk=pk, tenant=_tenant(slug), status="approved")
        Review.objects.filter(pk=review.pk).update(report_count=F("report_count") + 1)
        if review.report_count == 0:  # tell moderators once, not on every click
            notify(tenant=review.tenant, branch=review.branch, permission="website.manage", kind="review_reported",
                   title="A published review was reported")
        return Response({"detail": "Thank you."}, status=202)
