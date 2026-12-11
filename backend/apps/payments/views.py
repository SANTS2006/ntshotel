import json
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api import PERMS, call, error, valid
from apps.core.permissions import PasswordChangeNotPending
from apps.core.scoping import scope_queryset
from apps.reservations.models import Reservation
from apps.reservations.services import BookingError
from apps.reservations.views import _err

from . import monime, payouts, services, withdrawals
from .invoice import (current_invoice, invoice_pdf, issue_invoice, issue_note, issued_pdf, outstanding,
                      set_fiscal_reference)
from apps.tenants.billing import sync_payment as sync_billing_payment
from apps.tenants.models import BillingPayment

from .models import Invoice, Payment, Receipt, RefundPayout, WebhookEvent, Withdrawal
from .pdf import receipt_pdf
from .serializers import BookingRefundSerializer, RefundInput


class PaymentSerializer(serializers.ModelSerializer):
    booking = serializers.CharField(source="reservation.reference", read_only=True)
    receipt_id = serializers.UUIDField(source="receipt.id", read_only=True, default=None)

    class Meta:
        model = Payment
        fields = ["id", "reference", "booking", "provider", "method", "amount", "currency", "status", "external_reference",
                  "needs_review", "review_note", "review_resolution", "reviewed_at", "receipt_id", "completed_at", "created_at"]


class ManualPaymentSerializer(serializers.Serializer):
    reservation = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=["cash", "bank_transfer", "mobile_money", "card"])
    external_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    idempotency_key = serializers.CharField(max_length=64)


class ResolutionInput(serializers.Serializer):
    resolution = serializers.CharField(max_length=300)


class PaymentPermission(BasePermission):
    def has_permission(self, request, view):
        u = request.user
        if view.action == "create":
            return u.has_role_permission("payments.record_cash")
        if view.action == "resolve_review":
            return u.has_role_permission("payments.refund")
        return u.has_role_permission("payments.view_all") or u.has_role_permission("payments.view_own")


def visible_payments(user):
    """view_all: tenant/branch scoped. view_own (cashiers, receptionists): only what they recorded."""
    qs = scope_queryset(Payment.objects.select_related("reservation__guest", "receipt")
                        .order_by("-needs_review", "-created_at"), user)
    if not user.has_role_permission("payments.view_all"):
        qs = qs.filter(recorded_by=user)
    return qs


def _pdf_response(receipt):
    resp = HttpResponse(receipt_pdf(receipt), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{receipt.number}.pdf"'
    return resp


class PaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = PaymentSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, PaymentPermission]

    def get_queryset(self):
        return visible_payments(self.request.user)

    def create(self, request):
        s = ManualPaymentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        res = get_object_or_404(scope_queryset(Reservation.objects.all(), request.user), pk=d["reservation"])
        try:
            payment, created = services.record_manual_payment(
                res, d["amount"], d["method"], user=request.user, idempotency_key=d["idempotency_key"],
                external_reference=d.get("external_reference", ""), request=request)
        except services.BookingError as e:
            return _err(e)
        return Response(PaymentSerializer(payment).data, status=201 if created else 200)

    @action(detail=True, methods=["post"], url_path="resolve-review")
    def resolve_review(self, request, pk=None):
        d = valid(request, ResolutionInput)
        return call(PaymentSerializer, services.resolve_review, self.get_object(), d["resolution"], user=request.user,
                    request=request)

    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        return _pdf_response(get_object_or_404(Receipt, payment=self.get_object()))


class PayMyBookingView(APIView):
    """Customer starts an online payment for their own booking. The amount is decided by the server."""

    def post(self, request, pk):
        if not (request.user.is_customer and request.user.email_verified):
            return Response({"error": {"code": "forbidden", "detail": "Verified customers only."}}, status=403)
        res = get_object_or_404(Reservation, pk=pk, tenant=request.user.tenant, guest__user=request.user)
        try:
            payment = services.start_online_payment(res, user=request.user, request=request)
        except services.BookingError as e:
            return _err(e)
        except monime.MonimeError:
            return Response({"error": {"code": "provider_unavailable", "detail": "Payment provider unavailable. Try again."}}, status=502)
        return Response({"reference": payment.reference, "amount": str(payment.amount), "currency": payment.currency,
                         "checkout_url": payment.checkout_url}, status=status.HTTP_201_CREATED)


class MyReceiptSerializer(serializers.ModelSerializer):
    booking = serializers.CharField(source="reservation.reference", read_only=True)
    amount = serializers.DecimalField(source="payment.amount", max_digits=12, decimal_places=2, read_only=True)
    currency = serializers.CharField(source="payment.currency", read_only=True)

    class Meta:
        model = Receipt
        fields = ["id", "number", "booking", "amount", "currency", "created_at"]


class MyReceiptListView(APIView):
    def get(self, request):
        if not request.user.is_customer:
            return Response(status=403)
        qs = Receipt.objects.filter(tenant=request.user.tenant, reservation__guest__user=request.user) \
            .select_related("reservation", "payment").order_by("-created_at")
        return Response(MyReceiptSerializer(qs, many=True).data)


class MyReceiptView(APIView):
    def get(self, request, pk):
        if not request.user.is_customer:
            return Response(status=403)
        return _pdf_response(get_object_or_404(Receipt, pk=pk, tenant=request.user.tenant,
                                               reservation__guest__user=request.user))


@method_decorator(csrf_exempt, name="dispatch")
class MonimeReturnView(APIView):
    """Where Monime sends the browser back. Changes nothing based on this request; just redirects to the app."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, reference):
        payment = get_object_or_404(Payment, reference=reference, provider="monime")
        outcome = "cancelled" if request.query_params.get("cancelled") else "processing"
        url = f"{settings.FRONTEND_URL.rstrip('/')}/hotels/{payment.tenant.slug}/payment/{payment.reference}?state={outcome}"
        resp = HttpResponseRedirect(url)
        resp.status_code = 303
        return resp

    post = get


class MonimeWebhookView(APIView):
    """Signature + freshness check, event-id replay protection, then an authoritative status check with Monime."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def post(self, request, slug=None):
        raw = request.body
        owner, secret = None, None  # a hotel with its own Monime space has its own address and its own signing secret
        if slug:
            from apps.tenants.models import Tenant
            from apps.tenants.monime_creds import creds_for
            owner = Tenant.objects.filter(slug=slug).first()
            own = creds_for(owner) if owner else None
            if not own:
                return Response({"error": "unknown"}, status=404)
            secret = own[2]
        if not monime.verify_signature(raw, request.headers.get("monime-signature", ""), secret=secret):
            return Response({"error": "invalid signature"}, status=401)
        try:
            body = json.loads(raw)
            event_id, name = str(body["event"]["id"])[:80], str(body["event"]["name"])[:100]
            event_id = f"{owner.slug}:{event_id}" if owner else event_id
            object_id = str(body["object"]["id"])[:100]
        except (ValueError, KeyError, TypeError):
            return Response({"error": "malformed"}, status=400)
        if WebhookEvent.objects.filter(provider="monime", event_id=event_id).exists():
            return Response({"status": "duplicate"})
        if name.startswith("checkout_session."):
            payment = Payment.objects.filter(provider="monime", provider_session_id=object_id, **({"tenant": owner} if owner else {})).first()
            if payment:
                try:
                    services.sync_monime_payment(payment)
                except monime.MonimeError:
                    return Response({"error": "verification unavailable"}, status=503)  # Monime will retry
            elif not owner and (bp := BillingPayment.objects.filter(provider_session_id=object_id).first()):
                try:
                    sync_billing_payment(bp)
                except monime.MonimeError:
                    return Response({"error": "verification unavailable"}, status=503)
            else:
                return Response({"error": "unknown session"}, status=404)  # may arrive before we saved it: retry
        if name.startswith("payout."):
            from apps.tenants import platform_withdrawals
            from apps.tenants.models import PlatformWithdrawal
            pw = None if owner else PlatformWithdrawal.objects.filter(provider_payout_id=object_id).first()
            if pw:
                try:
                    platform_withdrawals.sync(pw)
                except monime.MonimeError:
                    return Response({"error": "verification unavailable"}, status=503)
            payout = RefundPayout.objects.select_related("tenant").filter(provider_payout_id=object_id, **({"tenant": owner} if owner else {})).first()
            if payout:  # other payouts in the same Monime space are not ours to track
                try:
                    payouts.sync(payout)
                except monime.MonimeError:
                    return Response({"error": "verification unavailable"}, status=503)
            withdrawal = Withdrawal.objects.select_related("tenant", "requested_by") \
                .filter(provider_payout_id=object_id, **({"tenant": owner} if owner else {})).first()
            if withdrawal:
                try:
                    withdrawals.sync(withdrawal)
                except monime.MonimeError:
                    return Response({"error": "verification unavailable"}, status=503)
        try:
            with transaction.atomic():
                WebhookEvent.objects.create(provider="monime", event_id=event_id, name=name, object_id=object_id)
        except IntegrityError:
            pass
        return Response({"status": "ok"})


from drf_spectacular.utils import extend_schema as _schema, extend_schema_view as _schema_view  # noqa: E402


@_schema_view(post=_schema(operation_id="webhooks_monime_hotel_create"))
class HotelMonimeWebhookView(MonimeWebhookView):
    """The same checks, for a hotel with its own Monime space: its own address and signing secret."""


# ------------------------------------------------------------------ invoices
def _invoice_file(content, filename):
    resp = HttpResponse(content, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp["Cache-Control"] = "no-store"
    return resp


def _invoice_response(res, user):
    return _invoice_file(invoice_pdf(res, user=user), f"invoice-{res.reference}.pdf")


class InvoiceSerializer(serializers.ModelSerializer):
    booking = serializers.CharField(source="reservation.reference", read_only=True)
    guest = serializers.SerializerMethodField()
    credits = serializers.CharField(source="credits.number", read_only=True, default="")
    outstanding = serializers.SerializerMethodField()
    fiscal_reference = serializers.CharField(source="record.fiscal_reference", read_only=True, default="")

    class Meta:
        model = Invoice
        fields = ["id", "number", "kind", "booking", "guest", "currency", "tax_amount", "total", "outstanding",
                  "credits", "reason", "fiscal_reference", "created_at"]

    def get_guest(self, obj) -> str:
        return obj.content["guest"]

    def get_outstanding(self, obj) -> str:
        return str(outstanding(obj)) if obj.kind == Invoice.Kind.INVOICE else ""


class CreditNoteInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    reason = serializers.CharField(max_length=300)


class FiscalReferenceInput(serializers.Serializer):
    reference = serializers.CharField(max_length=60)


class InvoiceViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Numbered invoices and credit notes. Nothing here can be edited or deleted."""
    serializer_class = InvoiceSerializer
    permission_classes = PERMS
    permission_map = {"list": ("accounting.view", "reservations.view"), "download": ("accounting.view", "reservations.view"),
                      "credit": ("payments.refund",), "debit": ("payments.refund",), "reissue": ("payments.refund",),
                      "refund": ("payments.refund",), "fiscal_reference": ("accounting.view", "payments.refund")}

    def get_queryset(self):
        qs = Invoice.objects.select_related("reservation", "credits", "record").prefetch_related("adjustments")
        return scope_queryset(qs, self.request.user).order_by("-created_at")

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        invoice = self.get_object()
        return _invoice_file(issued_pdf(invoice, user=request.user), f"{invoice.number}.pdf")

    @action(detail=True, methods=["post"])
    def credit(self, request, pk=None):
        return self._note(request, Invoice.Kind.CREDIT_NOTE)

    @action(detail=True, methods=["post"])
    def debit(self, request, pk=None):
        return self._note(request, Invoice.Kind.DEBIT_NOTE)

    def _note(self, request, kind):
        d = valid(request, CreditNoteInput)
        return call(InvoiceSerializer, issue_note, self.get_object(), kind, amount=d["amount"], reason=d["reason"],
                    user=request.user, request=request, status=201)

    @action(detail=True, methods=["post"])
    def refund(self, request, pk=None):
        """Give back money a credit note has freed. The usual refund rules and limits apply."""
        note = self.get_object()
        if note.kind != Invoice.Kind.CREDIT_NOTE:
            return error(BookingError("Refunds are recorded from a credit note."))
        d = valid(request, RefundInput)
        if d["amount"] > note.total:
            return error(BookingError(f"At most {note.total} {note.currency} can be refunded for this credit note."))
        return call(BookingRefundSerializer, services.refund_booking, note.reservation, user=request.user,
                    request=request, status=201, **d)

    @action(detail=True, methods=["post"], url_path="fiscal-reference")
    def fiscal_reference(self, request, pk=None):
        d = valid(request, FiscalReferenceInput)
        invoice = self.get_object()
        response = call(InvoiceSerializer, set_fiscal_reference, invoice, d["reference"], user=request.user,
                        request=request)
        if response.status_code == 200:
            return Response(InvoiceSerializer(self.get_object()).data)
        return response

    @action(detail=True, methods=["post"])
    def reissue(self, request, pk=None):
        """A replacement for a fully credited invoice, with the hotel and guest details as they are now."""
        old = self.get_object()
        if old.kind != Invoice.Kind.INVOICE or outstanding(old) > 0 or current_invoice(old.reservation):
            return error(BookingError("Only a fully credited invoice with no replacement can be issued again."))
        return call(InvoiceSerializer, issue_invoice, old.reservation, user=request.user, request=request, again=True,
                    status=201)


class InvoiceView(APIView):
    permission_classes = PERMS
    permission_map = {"*": ("reservations.view",)}

    def get(self, request, pk):
        qs = Reservation.objects.select_related("tenant", "guest", "package")
        return _invoice_response(get_object_or_404(scope_queryset(qs, request.user), pk=pk), request.user)


class MyInvoiceView(APIView):
    def get(self, request, pk):
        if not (request.user.is_customer and request.user.email_verified):
            raise PermissionDenied("Verified customers only.")
        return _invoice_response(get_object_or_404(
            Reservation.objects.select_related("tenant", "guest", "package"), pk=pk, tenant=request.user.tenant,
            guest__user=request.user), request.user)
