from datetime import date
from decimal import Decimal

from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import HasTenantPermission, PasswordChangeNotPending
from apps.core.scoping import scope_queryset
from apps.payments import services as payments
from apps.reservations.models import Reservation
from apps.reservations.serializers import ReservationSerializer
from apps.reservations.views import _err

from . import services
from .models import Folio, FolioLine

PERMS = [IsAuthenticated, PasswordChangeNotPending, HasTenantPermission]


class FolioLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = FolioLine
        fields = ["id", "kind", "description", "amount", "method", "reverses", "created_at"]


class FolioSerializer(serializers.ModelSerializer):
    lines = FolioLineSerializer(many=True, read_only=True)
    balance = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    reference = serializers.CharField(source="reservation.reference", read_only=True)
    guest = serializers.CharField(source="reservation.guest.full_name", read_only=True)

    class Meta:
        model = Folio
        fields = ["id", "reference", "guest", "status", "currency", "balance", "lines"]


class CheckInSerializer(serializers.Serializer):
    assignments = serializers.DictField(child=serializers.UUIDField(), required=False)  # {allocation_id: room_id}


class CheckOutSerializer(serializers.Serializer):
    allow_unpaid = serializers.BooleanField(default=False)


class ExtendSerializer(serializers.Serializer):
    new_check_out = serializers.DateField()


class TransferSerializer(serializers.Serializer):
    allocation = serializers.UUIDField()
    room = serializers.UUIDField()


class ChargeSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=sorted(services.CHARGE_KINDS))
    description = serializers.CharField(max_length=200)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))


class PaymentSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=["cash", "bank_transfer", "mobile_money", "card"])
    idempotency_key = serializers.CharField(max_length=64, required=False)
    external_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class ReverseSerializer(serializers.Serializer):
    line = serializers.UUIDField()
    reason = serializers.CharField(max_length=100)


def _run(fn, *a, **kw):
    try:
        return fn(*a, **kw), None
    except services.BookingError as e:
        return None, _err(e)


class StayViewSet(viewsets.GenericViewSet):
    """Front-desk operations on a reservation."""
    permission_classes = PERMS
    serializer_class = ReservationSerializer
    required_permission = {"check_out": "checkin.manage", "*": "checkin.manage"}

    def get_queryset(self):
        return scope_queryset(Reservation.objects.all(), self.request.user)

    def _body(self, ser_cls):
        s = ser_cls(data=self.request.data)
        s.is_valid(raise_exception=True)
        return s.validated_data

    def _done(self, res, err):
        return err or Response(ReservationSerializer(res).data)

    @action(detail=True, methods=["post"], url_path="check-in")
    def check_in(self, request, pk=None):
        d = self._body(CheckInSerializer)
        res, err = _run(services.check_in, self.get_object(), user=request.user, assignments=d.get("assignments"), request=request)
        return self._done(res, err)

    @action(detail=True, methods=["post"], url_path="check-out")
    def check_out(self, request, pk=None):
        d = self._body(CheckOutSerializer)
        if d["allow_unpaid"] and not request.user.has_role_permission("payments.refund"):
            return Response({"error": {"code": "forbidden", "detail": "Not authorised to waive an outstanding balance."}}, status=403)
        res, err = _run(services.check_out, self.get_object(), user=request.user, allow_unpaid=d["allow_unpaid"], request=request)
        return self._done(res, err)

    @action(detail=True, methods=["post"])
    def extend(self, request, pk=None):
        d = self._body(ExtendSerializer)
        res, err = _run(services.extend_stay, self.get_object(), d["new_check_out"], user=request.user, request=request)
        return self._done(res, err)

    @action(detail=True, methods=["post"])
    def transfer(self, request, pk=None):
        d = self._body(TransferSerializer)
        res, err = _run(services.transfer_room, self.get_object(), d["allocation"], d["room"], user=request.user, request=request)
        return self._done(res, err)


class FolioViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = PERMS
    serializer_class = FolioSerializer
    required_permission = {"list": "reservations.view", "retrieve": "reservations.view", "charges": "checkin.manage",
                           "payments": "payments.record_cash", "reverse": "payments.refund"}

    def get_queryset(self):
        qs = Folio.objects.select_related("reservation__guest").prefetch_related("lines").order_by("-created_at")
        qs = scope_queryset(qs, self.request.user)
        ref = self.request.query_params.get("reference")
        return qs.filter(reservation__reference__iexact=ref) if ref else qs

    @action(detail=True, methods=["post"])
    def charges(self, request, pk=None):
        s = ChargeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        line, err = _run(services.add_charge, self.get_object(), d["kind"], d["description"], d["amount"], user=request.user, request=request)
        return err or Response(FolioSerializer(self.get_object()).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def payments(self, request, pk=None):
        s = PaymentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        out, err = _run(payments.record_manual_payment, self.get_object().reservation, d["amount"], d["method"],
                        user=request.user, idempotency_key=d.get("idempotency_key"),
                        external_reference=d.get("external_reference", ""), request=request)
        if err:
            return err
        return Response(FolioSerializer(self.get_object()).data, status=status.HTTP_201_CREATED if out[1] else status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        s = ReverseSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        folio = self.get_object()
        line = get_object_or_404(FolioLine, pk=s.validated_data["line"], folio=folio)
        _, err = _run(services.reverse_line, line, reason=s.validated_data["reason"], user=request.user, request=request)
        return err or Response(FolioSerializer(self.get_object()).data)


class TodayView(APIView):
    """Reception dashboard numbers, from the database."""
    permission_classes = PERMS
    required_permission = "reservations.view"

    def get(self, request):
        today = date.today()
        res = scope_queryset(Reservation.objects.select_related("guest"), request.user)
        arrivals = res.filter(check_in__lte=today, status__in=["confirmed", "partially_paid"], check_out__gt=today)
        departures = res.filter(status="checked_in", check_out__lte=today)
        in_house = res.filter(status="checked_in")
        owing = scope_queryset(Folio.objects.filter(status="open"), request.user).annotate(b=Sum("lines__amount")).filter(b__gt=0)
        row = lambda r: {"id": str(r.id), "reference": r.reference, "guest": r.guest.full_name, "check_in": r.check_in, "check_out": r.check_out}  # noqa: E731
        return Response({"date": today, "arrivals": [row(r) for r in arrivals[:100]],
                         "departures": [row(r) for r in departures[:100]], "in_house_count": in_house.count(),
                         "outstanding_folios": owing.count()})
