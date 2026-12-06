from decimal import Decimal
from html import escape

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.cashiering.views import SalePaymentSerializer
from apps.core.api import PERMS, branch_for, call, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import TenantScopedViewSet, scope_queryset
from apps.guestcare.services import notify
from apps.notifications.email import send_email
from apps.tenants.models import Branch, Tenant

from . import services
from .models import EventBooking, EventInquiry, Venue

MONEY = {"max_digits": 12, "decimal_places": 2}


class VenueSerializer(serializers.ModelSerializer):
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)
    price_per_day = serializers.DecimalField(**MONEY, min_value=Decimal("0"))

    class Meta:
        model = Venue
        fields = ["id", "branch", "name", "description", "capacity", "price_per_day", "is_active"]
        read_only_fields = ["id"]
        validators = []


class InquirySerializer(serializers.ModelSerializer):
    class Meta:
        model = EventInquiry
        fields = ["id", "name", "email", "phone", "event_type", "expected_date", "expected_guests", "venue",
                  "requirements", "budget", "status", "quoted_amount", "quote_notes", "created_at"]


class PublicInquiryInput(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    email = serializers.EmailField()
    phone = serializers.RegexField(r"^\+?[0-9 ()-]{6,20}$")
    event_type = serializers.CharField(max_length=60)
    expected_date = serializers.DateField()
    expected_guests = serializers.IntegerField(min_value=1, max_value=100000)
    venue = serializers.UUIDField(required=False)
    requirements = serializers.CharField(required=False, allow_blank=True, max_length=2000, default="")
    budget = serializers.CharField(required=False, allow_blank=True, max_length=60, default="")

    def validate_expected_date(self, value):
        if value < timezone.localdate():
            raise serializers.ValidationError("Choose a future date.")
        return value


class QuoteInput(serializers.Serializer):
    quoted_amount = serializers.DecimalField(**MONEY, min_value=Decimal("0"))
    quote_notes = serializers.CharField(required=False, allow_blank=True, max_length=2000, default="")


class EventSerializer(serializers.ModelSerializer):
    paid = serializers.DecimalField(**MONEY, read_only=True)
    balance = serializers.DecimalField(**MONEY, read_only=True)
    payments = SalePaymentSerializer(source="ledger", many=True, read_only=True)

    class Meta:
        model = EventBooking
        fields = ["id", "venue", "title", "client_name", "client_email", "client_phone", "start_date", "end_date",
                  "guests", "amount", "paid", "balance", "status", "payments"]


class EventInput(serializers.Serializer):
    venue = TenantPrimaryKeyField(queryset=Venue.objects.all())
    inquiry = TenantPrimaryKeyField(queryset=EventInquiry.objects.all(), required=False)
    title = serializers.CharField(max_length=200)
    client_name = serializers.CharField(max_length=200)
    client_email = serializers.EmailField(required=False, allow_blank=True, default="")
    client_phone = serializers.CharField(required=False, allow_blank=True, max_length=30, default="")
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    guests = serializers.IntegerField(min_value=1)
    amount = serializers.DecimalField(**MONEY, min_value=Decimal("0"), required=False)


class StatusInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=EventBooking.Status.choices)


class PaymentInput(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=["cash", "mobile_money", "card", "bank_transfer"])
    reference = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")


class VenueViewSet(TenantScopedViewSet):
    base_queryset = Venue.objects.all().order_by("name")
    serializer_class = VenueSerializer
    permission_classes = PERMS
    permission_map = {"*": ("events.manage",)}

    def perform_create(self, serializer):
        d = serializer.validated_data
        branch = branch_for(self.request.user, d.get("branch"))
        if Venue.objects.filter(branch=branch, name__iexact=d["name"]).exists():
            raise serializers.ValidationError({"name": "A venue with this name already exists."})
        serializer.save(tenant=self.request.user.tenant, branch=branch)

    def perform_update(self, serializer):
        venue = serializer.instance
        name = serializer.validated_data.get("name", venue.name)
        if Venue.objects.filter(branch=venue.branch, name__iexact=name).exclude(pk=venue.pk).exists():
            raise serializers.ValidationError({"name": "A venue with this name already exists."})
        serializer.save(branch=venue.branch)  # venues never move branch

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])


class InquiryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = InquirySerializer
    permission_classes = PERMS
    permission_map = {"*": ("events.manage",)}

    def get_queryset(self):
        return scope_queryset(EventInquiry.objects.order_by("-created_at"), self.request.user)

    @action(detail=True, methods=["post"])
    def quote(self, request, pk=None):
        inquiry = self.get_object()
        d = valid(request, QuoteInput)
        inquiry.quoted_amount, inquiry.quote_notes, inquiry.status = d["quoted_amount"], d["quote_notes"], "quoted"
        inquiry.save()
        t = inquiry.tenant
        send_email(inquiry.email, f"{t.name}: your event quotation",
                   f"<h2>{escape(t.name)}</h2><p>Hello {escape(inquiry.name)}, our quotation for your {escape(inquiry.event_type)} "
                   f"is <b>{t.currency} {inquiry.quoted_amount}</b>.</p><p>{escape(inquiry.quote_notes)}</p>", sender_name=t.name, tenant=t)
        return Response(InquirySerializer(inquiry).data)


class EventViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = EventSerializer
    permission_classes = PERMS
    permission_map = {"payments": ("events.manage", "payments.record_cash"), "*": ("events.manage",)}

    def get_queryset(self):
        return scope_queryset(EventBooking.objects.order_by("-start_date"), self.request.user)

    def create(self, request):
        d = valid(request, EventInput)
        return call(EventSerializer, services.book_venue, status=201, user=request.user, request=request, **d)

    @action(detail=True, methods=["post"], url_path="set-status")
    def set_status(self, request, pk=None):
        d = valid(request, StatusInput)
        return call(EventSerializer, services.set_status, self.get_object(), d["status"], user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def payments(self, request, pk=None):
        d = valid(request, PaymentInput)
        return call(EventSerializer, services.record_event_payment, self.get_object(), status=201, user=request.user,
                    request=request, **d)


class PublicVenuesView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        tenant = get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)
        return Response([{"id": str(v.id), "name": v.name, "description": v.description, "capacity": v.capacity}
                         for v in Venue.objects.filter(tenant=tenant, is_active=True)])


class PublicInquiryView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request, slug):
        tenant = get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)
        d = dict(valid(request, PublicInquiryInput))
        venue_id = d.pop("venue", None)
        venue = get_object_or_404(Venue, pk=venue_id, tenant=tenant, is_active=True) if venue_id else None
        branch = venue.branch if venue else get_object_or_404(Branch, tenant=tenant, is_main=True)
        inquiry = EventInquiry.objects.create(tenant=tenant, branch=branch, venue=venue, **d)
        notify(tenant=tenant, branch=branch, permission="events.manage", kind="event_inquiry",
               title="New event inquiry", body=f"{inquiry.event_type} on {inquiry.expected_date}")
        send_email(inquiry.email, f"{tenant.name}: we received your event inquiry",
                   f"<h2>{escape(tenant.name)}</h2><p>Hello {escape(inquiry.name)}, thank you. Our events team will be in touch.</p>",
                   sender_name=tenant.name, tenant=tenant)
        return Response({"detail": "Inquiry received."}, status=201)
