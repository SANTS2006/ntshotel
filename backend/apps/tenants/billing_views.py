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

from apps.payments import monime

from decimal import Decimal

from rest_framework.exceptions import PermissionDenied

from apps.accounts.models import User

from . import billing, platform_withdrawals
from django.utils import timezone

from apps.audit_logs.service import log_action

from .models import FEATURES, BillingInvoice, BillingPayment, Plan, PlanPriceChange, PlatformWithdrawal, Subscription, SubscriptionEvent, Tenant, validate_currency


class PlanSerializer(serializers.ModelSerializer):
    hotels = serializers.SerializerMethodField()
    status = serializers.CharField(read_only=True)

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
        fields = ["id", "name", "code", "description", "price", "annual_price", "currency", "interval", "trial_days", "max_rooms", "max_branches",
                  "max_staff", "max_storage_mb", "features", "is_active", "status", "hotels"]
        read_only_fields = ["id", "hotels", "status"]

    def validate(self, attrs):
        # a price is changed through change-price, which keeps the history and protects hotels already on the plan
        if self.instance and any(k in attrs and attrs[k] != getattr(self.instance, k) for k in ("price", "currency", "interval")):
            raise serializers.ValidationError({"price": "Use Change price to change the price, currency or billing interval."})
        if attrs.get("annual_price") is not None and (attrs.get("interval") or (self.instance.interval if self.instance else "monthly")) != "monthly":
            raise serializers.ValidationError({"annual_price": "An annual price belongs on a monthly plan."})
        if attrs.get("annual_price") is not None and attrs["annual_price"] < 0:
            raise serializers.ValidationError({"annual_price": "A price cannot be negative."})
        for key in ("price",):
            if key in attrs and attrs[key] < 0:
                raise serializers.ValidationError({key: "A price cannot be negative."})
        return attrs

    def create(self, validated_data):
        plan = super().create(validated_data)
        PlanPriceChange.objects.create(plan=plan, old_price=None, new_price=plan.price, new_currency=plan.currency, interval=plan.interval,
                                       effective_date=timezone.localdate(), applied=True, reason="Plan created")
        log_action("plan.created", user=self.context["request"].user, resource=plan, new={"code": plan.code, "price": str(plan.price)})
        return plan

    def update(self, instance, validated_data):
        before = {k: str(getattr(instance, k)) for k in validated_data}
        old = instance.annual_price
        plan = super().update(instance, validated_data)
        if plan.annual_price is not None and old != plan.annual_price:
            billing.annual_price_changed(plan, old)
        log_action("plan.updated", user=self.context["request"].user, resource=plan, previous=before, new={k: str(v) for k, v in validated_data.items()})
        return plan


class PriceInput(serializers.Serializer):
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    currency = serializers.CharField(max_length=3, required=False, validators=[validate_currency])
    reason = serializers.CharField(max_length=300)
    effective_date = serializers.DateField(required=False)
    apply_to_existing = serializers.BooleanField(default=False)
    confirm = serializers.BooleanField(default=False)


class MigrateInput(serializers.Serializer):
    to_plan = serializers.PrimaryKeyRelatedField(queryset=Plan.objects.all())
    confirm = serializers.BooleanField(default=False)


class PlanViewSet(viewsets.ModelViewSet):
    queryset = Plan.objects.all()
    serializer_class = PlanSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    def get_queryset(self):
        qs = super().get_queryset()
        return qs if self.request.query_params.get("archived") else qs.filter(archived_at__isnull=True) if self.action == "list" else qs

    def destroy(self, request, *a, **k):
        plan = self.get_object()
        if plan.subscriptions.exists():
            raise ValidationError({"detail": "This plan has been used by hotels, so it is kept for their history. Archive it instead."})
        log_action("plan.deleted", user=request.user, new={"code": plan.code, "name": plan.name})
        return super().destroy(request, *a, **k)

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["get"])
    def impact(self, request, pk=None):
        """What deleting or retiring this plan would touch, to show before asking for confirmation."""
        plan = self.get_object()
        return Response({"name": plan.name, "code": plan.code, **billing.impact(plan)})

    @extend_schema(request=PriceInput, responses=PlanSerializer)
    @action(detail=True, methods=["post"], url_path="change-price")
    def change_price(self, request, pk=None):
        d = valid(request, PriceInput)
        plan = self.get_object()
        billing.change_price(plan, price=d["price"], currency=d.get("currency"), reason=d["reason"], user=request.user,
                             effective=d.get("effective_date"), apply_to_existing=d["apply_to_existing"], confirm=d["confirm"])
        plan.refresh_from_db()
        return Response(PlanSerializer(plan).data)

    @extend_schema(request=None, responses=dict)
    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def subscribers(self, request, pk=None):
        """The hotels on this plan, with what each pays and until when."""
        plan = self.get_object()
        return Response({"plan": plan.name, "currency": plan.currency, "hotels": [
            {"id": str(s.tenant_id), "hotel": s.tenant.name, "slug": s.tenant.slug, "hotel_status": s.tenant.status, "subscription": s.status,
             "cycle": s.cycle, "price": str(s.price), "negotiated": s.price_override is not None, "period_end": s.period_end, "trial_ends_at": s.trial_ends_at}
            for s in billing.subscribers(plan).order_by("tenant__name")]})

    @action(detail=True, methods=["get"], url_path="price-history")
    def price_history(self, request, pk=None):
        rows = self.get_object().price_changes.select_related("changed_by")
        return Response([{"old_price": r.old_price, "new_price": r.new_price, "old_currency": r.old_currency, "new_currency": r.new_currency,
                          "interval": r.interval, "effective_date": r.effective_date, "applied": r.applied, "applies_to_existing_hotels": r.apply_to_existing,
                          "reason": r.reason, "changed_by": r.changed_by.email if r.changed_by else "", "changed_at": r.created_at} for r in rows])

    @extend_schema(request=None, responses=PlanSerializer)
    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        plan = self.get_object()
        plan.is_active, plan.archived_at = True, None
        plan.save(update_fields=["is_active", "archived_at", "updated_at"])
        log_action("plan.activated", user=request.user, resource=plan)
        return Response(PlanSerializer(plan).data)

    @extend_schema(request=None, responses=PlanSerializer)
    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        plan = self.get_object()
        billing.retire(plan, archive=False, user=request.user)
        return Response(PlanSerializer(plan).data)

    @extend_schema(request=None, responses=PlanSerializer)
    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        plan = self.get_object()
        billing.retire(plan, archive=True, user=request.user)
        return Response(PlanSerializer(plan).data)

    @extend_schema(request=None, responses=PlanSerializer)
    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        plan = self.get_object()
        plan.archived_at = None
        plan.save(update_fields=["archived_at", "updated_at"])
        log_action("plan.restored", user=request.user, resource=plan)
        return Response(PlanSerializer(plan).data)

    @extend_schema(request=MigrateInput, responses=dict)
    @action(detail=True, methods=["post"])
    def migrate(self, request, pk=None):
        """Without `confirm`, only shows what would happen. With it, moves every hotel that fits."""
        d = valid(request, MigrateInput)
        old, new = self.get_object(), d["to_plan"]
        if d["confirm"]:
            return Response(billing.migrate_plan(old, new, user=request.user))
        return Response({"preview": billing.migration_preview(old, new)})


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
        return {k: getattr(obj.plan, f"max_{k}") for k in billing.COUNTED}

    def get_unpaid(self, obj) -> str:
        from django.db.models import Sum
        return str(obj.invoices.filter(status="sent").aggregate(t=Sum("amount"))["t"] or 0)

    class Meta:
        model = Subscription
        fields = ["id", "tenant", "hotel", "plan", "plan_name", "status", "period_start", "period_end", "trial_ends_at", "price",
                  "price_override", "currency", "billing_interval", "cancel_at_period_end", "notes", "usage", "limits", "unpaid"]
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
        sub = billing.assign_plan(d["tenant"], d["plan"], price_override=d.get("price_override"), notes=d.get("notes", ""), user=request.user)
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
    finance_write = True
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
    billing_portal = True  # open to the hotel's administrator even while the hotel is paused for non-payment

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
            "locked": bool(sub and sub.locked),
            "can_pay_online": monime.is_configured(),
            "payments": [{"reference": p.reference, "invoice": p.invoice.number, "amount": p.amount, "currency": p.currency, "status": p.status, "created_at": p.created_at}
                         for p in BillingPayment.objects.filter(tenant=tenant).select_related("invoice")[:50]],
            "pay_to": settings.PLATFORM_CONTACT_EMAIL,
        })


class HotelInvoicePdfView(APIView):
    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}
    billing_portal = True

    @extend_schema(responses={200: bytes})
    def get(self, request, pk):
        inv = BillingInvoice.objects.filter(tenant=request.user.tenant, pk=pk).exclude(status="draft").select_related("tenant").first()
        if not inv:
            from django.http import Http404
            raise Http404
        return pdf_response(inv)


def _own_invoice(request, pk):
    inv = BillingInvoice.objects.filter(tenant=request.user.tenant, pk=pk, status="sent").select_related("tenant").first()
    if not inv:
        from django.http import Http404
        raise Http404
    return inv


class ChangePlanInput(serializers.Serializer):
    plan = serializers.PrimaryKeyRelatedField(queryset=Plan.objects.filter(is_active=True, archived_at__isnull=True))
    confirm = serializers.BooleanField(default=False)


class HotelPlansView(APIView):
    """The plans this hotel may move to, and what moving would cost or require."""

    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}
    billing_portal = True

    @extend_schema(responses={200: dict})
    def get(self, request):
        sub = getattr(request.user.tenant, "subscription", None)
        out = []
        for plan in Plan.objects.filter(is_active=True, archived_at__isnull=True).order_by("price"):
            try:
                quote = billing.plan_change_quote(sub, plan) if sub else None
            except ValidationError as exc:
                quote = {"unavailable": str(exc.detail.get("plan", [""])[0]) if isinstance(exc.detail, dict) else ""}
            out.append({**PlanSerializer(plan).data, "current": bool(sub and sub.plan_id == plan.pk), "quote": quote})
        return Response({"plans": out, "scheduled": sub.next_plan.name if sub and sub.next_plan_id else None})

    @extend_schema(request=ChangePlanInput, responses={200: dict})
    def post(self, request):
        sub = getattr(request.user.tenant, "subscription", None)
        if not sub:
            raise ValidationError({"detail": "No plan has been set up for this hotel yet."})
        d = valid(request, ChangePlanInput)
        if not d["confirm"]:
            return Response({"quote": billing.plan_change_quote(sub, d["plan"])})
        return Response(billing.change_plan(sub, d["plan"], user=request.user))


class CycleInput(serializers.Serializer):
    cycle = serializers.ChoiceField(choices=["monthly", "yearly"])


class HotelCycleView(APIView):
    """Pay a monthly plan once a year at its annual price, or back to monthly, from the next invoice."""

    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}
    billing_portal = True

    @extend_schema(request=CycleInput, responses={200: dict})
    def post(self, request):
        sub = getattr(request.user.tenant, "subscription", None)
        if not sub:
            raise ValidationError({"detail": "No plan has been set up for this hotel yet."})
        billing.set_cycle(sub, valid(request, CycleInput)["cycle"], user=request.user)
        sub.refresh_from_db()
        return Response({"cycle": sub.cycle, "price": str(sub.price)})


class HotelInvoicePayView(APIView):
    """Start paying one of this hotel's own invoices. The money goes to the platform's account, never the hotel's."""

    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}
    billing_portal = True

    @extend_schema(request=None, responses={201: dict})
    def post(self, request, pk):
        inv = _own_invoice(request, pk)
        back = f"{settings.FRONTEND_URL.rstrip('/')}/app/billing?paid={inv.number}"
        bp = billing.start_payment(inv, return_url=back)
        return Response({"checkout_url": bp.checkout_url, "reference": bp.reference}, status=201)


class HotelInvoiceVerifyView(APIView):
    """After coming back from the payment page: ask Monime (not the browser) whether it was paid."""

    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}
    billing_portal = True

    @extend_schema(request=None, responses={200: dict})
    def post(self, request, pk):
        inv = BillingInvoice.objects.filter(tenant=request.user.tenant, pk=pk).first()
        if not inv:
            from django.http import Http404
            raise Http404
        for bp in inv.payments.filter(status="pending"):
            try:
                billing.sync_payment(bp)
            except monime.MonimeError:
                raise ValidationError({"detail": "Could not check the payment yet. Try again in a moment."})
        inv.refresh_from_db()
        return Response({"status": inv.status})


class PaymentSerializer(serializers.ModelSerializer):
    hotel = serializers.CharField(source="tenant.name", read_only=True)
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)

    class Meta:
        model = BillingPayment
        fields = ["id", "reference", "hotel", "invoice_number", "amount", "currency", "status", "provider_session_id", "created_at"]
        read_only_fields = fields


class PaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Every subscription payment attempt, for the platform's finance view."""
    queryset = BillingPayment.objects.select_related("tenant", "invoice")
    serializer_class = PaymentSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]
    filterset_fields = ("status", "tenant")


class PlatformWithdrawalSerializer(serializers.ModelSerializer):
    requested_by = serializers.CharField(source="requested_by.email", read_only=True, default=None)

    class Meta:
        model = PlatformWithdrawal
        fields = ["id", "number", "amount", "currency", "provider_id", "phone", "status", "requested_by", "failure_code", "sent_at", "completed_at"]
        read_only_fields = fields


class PlatformWithdrawalInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    provider_id = serializers.ChoiceField(choices=list(monime.MOMO_PROVIDERS))
    phone = serializers.CharField(max_length=20)
    password = serializers.CharField(max_length=128, write_only=True, trim_whitespace=False)
    otp = serializers.CharField(max_length=20, required=False, allow_blank=True, write_only=True)
    idempotency_key = serializers.CharField(max_length=64)


class PlatformWithdrawalViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """The platform's own revenue. Super and finance administrators only; never a hotel's money."""
    queryset = PlatformWithdrawal.objects.select_related("requested_by")
    serializer_class = PlatformWithdrawalSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]
    finance_only = True
    finance_write = True

    def get_throttles(self):
        if self.action == "create":
            from rest_framework.throttling import ScopedRateThrottle
            self.throttle_scope = "auth"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def _allowed(self, request):
        if request.user.platform_role not in ("super", "finance"):
            raise PermissionDenied("Only a super or finance administrator may see or move platform revenue.")

    def list(self, request, *a, **k):
        self._allowed(request)
        return super().list(request, *a, **k)

    @extend_schema(responses={200: dict})
    @action(detail=False, methods=["get"])
    def summary(self, request):
        self._allowed(request)
        try:
            platform_withdrawals.account()
            enabled, why = True, ""
        except ValidationError as exc:
            enabled, why = False, str(exc.detail.get("detail", [""])[0])
        return Response({"enabled": enabled, "reason": why, "two_step": request.user.mfa_enabled, **{k: str(v) for k, v in platform_withdrawals.balance().items()}})

    @extend_schema(request=None, responses=PlatformWithdrawalSerializer)
    @action(detail=True, methods=["post"])
    def sync(self, request, pk=None):
        self._allowed(request)
        try:
            return Response(PlatformWithdrawalSerializer(platform_withdrawals.sync(self.get_object())).data)
        except monime.MonimeError:
            return Response({"error": {"code": "provider_unavailable", "detail": "Monime could not be reached."}}, status=502)

    @extend_schema(responses={200: bytes})
    @action(detail=False, methods=["get"])
    def export(self, request):
        """The withdrawal history as a spreadsheet file."""
        import csv
        self._allowed(request)
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="platform-withdrawals.csv"'
        out = csv.writer(resp)
        out.writerow(["number", "amount", "currency", "status", "phone_ends", "requested_by", "sent_at", "completed_at", "failure"])
        for w in PlatformWithdrawal.objects.select_related("requested_by"):
            out.writerow([w.number, w.amount, w.currency, w.status, w.phone[-3:], w.requested_by.email if w.requested_by else "", w.sent_at, w.completed_at or "", w.failure_code])
        return resp

    @extend_schema(request=PlatformWithdrawalInput, responses={201: PlatformWithdrawalSerializer})
    def create(self, request):
        self._allowed(request)
        from apps.accounts.security import second_factor_error
        d = dict(valid(request, PlatformWithdrawalInput))
        password, otp = d.pop("password"), d.pop("otp", "")
        if not request.user.check_password(password):
            log_action("platform_withdrawal.wrong_password", request=request)
            return Response({"error": {"code": "password_invalid", "detail": "That password is not right."}}, status=403)
        refused = second_factor_error(request.user, otp)
        if refused is not None:
            refused.status_code = 429 if refused.status_code == 429 else 403
            return refused
        try:
            w, created = platform_withdrawals.request_withdrawal(user=request.user, request=request, **d)
        except monime.MonimeError:
            return Response({"error": {"code": "provider_unavailable", "detail": "Monime could not be reached."}}, status=502)
        return Response(PlatformWithdrawalSerializer(w).data, status=201 if created else 200)


class PlatformAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "platform_role", "is_active"]
        read_only_fields = ["id", "email", "full_name"]


class PlatformAdminViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Who on the platform team may do what. Only a super administrator can change it, and never their own role."""
    queryset = User.objects.filter(is_platform_admin=True, tenant__isnull=True).order_by("email")
    serializer_class = PlatformAdminSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]
    http_method_names = ["get", "patch", "head", "options"]

    def update(self, request, *a, **k):
        if request.user.platform_role != "super":
            raise PermissionDenied("Only a super administrator can change roles.")
        target = self.get_object()
        if target.pk == request.user.pk:
            raise ValidationError({"detail": "You cannot change your own role."})
        before = target.platform_role
        resp = super().update(request, *a, **k)
        log_action("platform.role_changed", request=request, resource=target, previous={"role": before}, new={"role": request.data.get("platform_role")})
        return resp
