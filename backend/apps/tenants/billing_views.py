"""Plans, subscriptions and invoices: the platform admin's screens, and the hotel's own billing page."""
from io import BytesIO

from django.conf import settings
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api import PERMS, valid
from apps.core.permissions import IsPlatformAdmin, PasswordChangeNotPending

from . import billing
from .models import FEATURES, BillingInvoice, Plan, Subscription, Tenant, validate_currency


class PlanSerializer(serializers.ModelSerializer):
    hotels = serializers.SerializerMethodField()

    def get_hotels(self, obj) -> int:
        return obj.subscriptions.count()

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        for key in ("max_rooms", "max_branches", "max_staff"):
            if data.get(key) == "":
                data[key] = None  # blank means unlimited
        return super().to_internal_value(data)

    def validate_features(self, value):
        bad = [v for v in value if v not in FEATURES]
        if bad:
            raise serializers.ValidationError(f"Unknown features: {', '.join(bad)}. Use: {', '.join(FEATURES)}.")
        return value

    class Meta:
        model = Plan
        fields = ["id", "name", "code", "description", "price", "currency", "interval", "trial_days", "max_rooms", "max_branches",
                  "max_staff", "features", "is_active", "hotels"]
        read_only_fields = ["id", "hotels"]


class PlanViewSet(viewsets.ModelViewSet):
    queryset = Plan.objects.all()
    serializer_class = PlanSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    def destroy(self, request, *a, **k):
        plan = self.get_object()
        if plan.subscriptions.exists():
            raise ValidationError({"detail": "Hotels are on this plan. Switch them to another plan, or mark it not active instead."})
        return super().destroy(request, *a, **k)


class SubscriptionSerializer(serializers.ModelSerializer):
    hotel = serializers.CharField(source="tenant.name", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    currency = serializers.CharField(source="plan.currency", read_only=True)
    usage = serializers.SerializerMethodField()
    limits = serializers.SerializerMethodField()
    unpaid = serializers.SerializerMethodField()

    def get_usage(self, obj) -> dict:
        return billing.usage(obj.tenant)

    def get_limits(self, obj) -> dict:
        return {k: getattr(obj.plan, f"max_{k}") for k in ("rooms", "branches", "staff")}

    def get_unpaid(self, obj) -> str:
        from django.db.models import Sum
        return str(obj.invoices.filter(status="sent").aggregate(t=Sum("amount"))["t"] or 0)

    class Meta:
        model = Subscription
        fields = ["id", "tenant", "hotel", "plan", "plan_name", "status", "period_start", "period_end", "trial_ends_at", "price",
                  "price_override", "currency", "cancel_at_period_end", "notes", "usage", "limits", "unpaid"]
        read_only_fields = ["id", "hotel", "plan_name", "status", "period_start", "period_end", "trial_ends_at", "price", "currency",
                            "usage", "limits", "unpaid"]


class SubscriptionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = Subscription.objects.select_related("tenant", "plan").order_by("tenant__name")
    serializer_class = SubscriptionSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    def create(self, request, *a, **k):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if Subscription.objects.filter(tenant=d["tenant"]).exists():
            raise ValidationError({"tenant": "This hotel already has a plan. Change it from the list."})
        sub = billing.assign_plan(d["tenant"], d["plan"], price_override=d.get("price_override"), notes=d.get("notes", ""))
        return Response(self.get_serializer(sub).data, status=201)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """Stop at the end of the paid period; no further invoice is raised."""
        sub = self.get_object()
        sub.cancel_at_period_end = True
        sub.save(update_fields=["cancel_at_period_end", "updated_at"])
        return Response(self.get_serializer(sub).data)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        """Undo a pending cancellation, or bring back a cancelled or suspended hotel."""
        sub = self.get_object()
        sub.cancel_at_period_end = False
        if sub.status in (Subscription.Status.CANCELLED, Subscription.Status.SUSPENDED, Subscription.Status.PAST_DUE):
            sub.status = Subscription.Status.ACTIVE
            Tenant.objects.filter(pk=sub.tenant_id, status=Tenant.Status.SUSPENDED).update(status=Tenant.Status.ACTIVE)
        sub.save()
        return Response(self.get_serializer(sub).data)


class PlatformBillSerializer(serializers.ModelSerializer):
    hotel = serializers.CharField(source="tenant.name", read_only=True)

    class Meta:
        model = BillingInvoice
        fields = ["id", "number", "tenant", "hotel", "description", "period_start", "period_end", "amount", "currency", "status",
                  "issued_on", "due_on", "sent_at", "paid_at", "payment_method", "payment_reference", "notes"]
        read_only_fields = ["id", "number", "hotel", "status", "issued_on", "sent_at", "paid_at", "payment_method", "payment_reference"]
        extra_kwargs = {"due_on": {"required": False}, "currency": {"required": False}}

    def validate_currency(self, value):
        validate_currency(value)
        return value

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Enter an amount above zero.")
        return value


class PaidInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=["bank_transfer", "mobile_money", "cash", "other"], default="bank_transfer")
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


def invoice_pdf(inv):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = BytesIO()
    width, height = A4
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Invoice {inv.number}")
    c.setFillColor(HexColor("#101b2d"))
    c.rect(0, height - 90, width, 90, fill=1, stroke=0)
    c.setFillColor(HexColor("#ffffff"))
    c.setFont("Helvetica-Bold", 20)
    c.drawString(40, height - 50, settings.PLATFORM_NAME[:40])
    c.setFont("Helvetica", 10)
    c.drawString(40, height - 70, "INVOICE" + ("  (VOID)" if inv.status == "void" else "  (PAID)" if inv.status == "paid" else ""))
    c.setFillColor(HexColor("#111111"))
    y = height - 130
    rows = [("Invoice no.", inv.number), ("Billed to", inv.tenant.name[:60]), ("Issued", inv.issued_on), ("Due", inv.due_on),
            ("Description", inv.description[:80])]
    if inv.period_start:
        rows.append(("Period", f"{inv.period_start} to {inv.period_end}"))
    rows.append(("Amount", f"{inv.currency} {inv.amount:,.2f}"))
    if inv.paid_at:
        rows.append(("Paid", f"{inv.paid_at:%Y-%m-%d} {inv.payment_reference}".strip()))
    for label, value in rows:
        c.setFont("Helvetica", 10)
        c.drawString(40, y, label)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(150, y, str(value))
        y -= 24
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_response(inv):
    resp = HttpResponse(invoice_pdf(inv), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{inv.number}.pdf"'
    return resp


class BillViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    queryset = BillingInvoice.objects.select_related("tenant").order_by("-sequence")
    serializer_class = PlatformBillSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]
    filterset_fields = ("status", "tenant")

    def create(self, request, *a, **k):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        inv = billing.raise_invoice(tenant=d["tenant"], amount=d["amount"], description=d["description"], due_on=d.get("due_on"),
                                    currency=d.get("currency") or d["tenant"].currency, notes=d.get("notes", ""))
        return Response(self.get_serializer(inv).data, status=201)

    @extend_schema(request=None, responses=PlatformBillSerializer)
    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        inv = self.get_object()
        if inv.status in ("paid", "void"):
            raise ValidationError({"detail": f"This invoice is {inv.status}."})
        billing.send_invoice(inv)
        return Response(self.get_serializer(inv).data)

    @extend_schema(request=PaidInput, responses=PlatformBillSerializer)
    @action(detail=True, methods=["post"], url_path="mark-paid")
    def mark_paid(self, request, pk=None):
        d = valid(request, PaidInput)
        return Response(self.get_serializer(billing.mark_paid(self.get_object(), method=d["method"], reference=d["reference"])).data)

    @extend_schema(request=None, responses=PlatformBillSerializer)
    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        return Response(self.get_serializer(billing.void(self.get_object())).data)

    @extend_schema(request=None, responses={200: bytes})
    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        return pdf_response(self.get_object())


class RunCycleView(APIView):
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    @extend_schema(request=None, responses={200: dict})
    def post(self, request):
        return Response(billing.run_cycle())


class HotelBillingView(APIView):
    """The hotel's own plan, what it has used, and the invoices addressed to it. Never another hotel's."""

    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}

    @extend_schema(responses={200: dict})
    def get(self, request):
        tenant = request.user.tenant
        sub = getattr(tenant, "subscription", None)
        invoices = BillingInvoice.objects.filter(tenant=tenant).exclude(status="draft")
        return Response({
            "plan": PlanSerializer(sub.plan).data if sub else None,
            "subscription": SubscriptionSerializer(sub).data if sub else None,
            "features": {code: {"label": label, "included": bool(sub is None or code in (sub.plan.features or []))} for code, label in FEATURES.items()},
            "invoices": PlatformBillSerializer(invoices, many=True).data,
            "pay_to": settings.PLATFORM_CONTACT_EMAIL,
        })


class HotelInvoicePdfView(APIView):
    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}

    @extend_schema(responses={200: bytes})
    def get(self, request, pk):
        inv = BillingInvoice.objects.filter(tenant=request.user.tenant, pk=pk).exclude(status="draft").select_related("tenant").first()
        if not inv:
            from django.http import Http404
            raise Http404
        return pdf_response(inv)
