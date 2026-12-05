from decimal import Decimal

from django.shortcuts import get_object_or_404
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import PERMS, error, valid
from apps.core.scoping import scope_queryset
from apps.reservations.models import Reservation
from apps.reservations.services import BookingError

from . import monime, payouts
from .models import RefundPayout


class RefundPayoutSerializer(serializers.ModelSerializer):
    booking = serializers.CharField(source="reservation.reference", read_only=True)

    class Meta:
        model = RefundPayout
        fields = ["id", "reservation", "booking", "amount", "currency", "provider_id", "phone", "reason", "status",
                  "provider_payout_id", "failure_code", "sent_at", "created_at"]


class RefundPayoutInput(serializers.Serializer):
    reservation = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    provider_id = serializers.ChoiceField(choices=list(monime.MOMO_PROVIDERS))
    phone = serializers.CharField(max_length=20)
    reason = serializers.CharField(max_length=300)


class LinkInput(serializers.Serializer):
    provider_payout_id = serializers.CharField(max_length=100)


class RefundPayoutViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = RefundPayoutSerializer
    permission_classes = PERMS
    permission_map = {"list": ("payments.refund", "payments.view_all"),
                      "retrieve": ("payments.refund", "payments.view_all"), "*": ("payments.refund",)}

    def get_queryset(self):
        return scope_queryset(RefundPayout.objects.select_related("reservation", "tenant").order_by("-created_at"),
                              self.request.user)

    def _run(self, fn, *args, status=200, **kwargs):
        try:
            payout = fn(*args, **kwargs)
        except BookingError as e:
            return error(e)
        except monime.MonimeError:
            return Response({"error": {"code": "provider_unavailable", "detail": "Monime could not be reached."}},
                            status=502)
        return Response(RefundPayoutSerializer(payout).data, status=status)

    def create(self, request):
        d = dict(valid(request, RefundPayoutInput))
        res = get_object_or_404(scope_queryset(Reservation.objects.all(), request.user), pk=d.pop("reservation"))
        return self._run(payouts.request_payout, res, user=request.user, request=request, status=201, **d)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self._run(payouts.approve, self.get_object(), user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._run(payouts.cancel, self.get_object(), user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def sync(self, request, pk=None):
        return self._run(payouts.sync, self.get_object())

    @action(detail=True, methods=["post"])
    def link(self, request, pk=None):
        d = valid(request, LinkInput)
        return self._run(payouts.link, self.get_object(), d["provider_payout_id"], user=request.user, request=request)
