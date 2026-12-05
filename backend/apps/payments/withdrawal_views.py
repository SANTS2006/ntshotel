from decimal import Decimal

from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.accounts.security import second_factor_error
from apps.audit_logs.service import log_action
from apps.core.api import PERMS, error, valid
from apps.reservations.services import BookingError

from . import monime, withdrawals
from .models import Withdrawal


class WithdrawalSerializer(serializers.ModelSerializer):
    requested_by = serializers.CharField(source="requested_by.email", read_only=True, default=None)

    class Meta:
        model = Withdrawal
        fields = ["id", "number", "amount", "currency", "provider_id", "phone", "status", "requested_by",
                  "provider_payout_id", "failure_code", "sent_at", "completed_at", "created_at"]


class WithdrawalInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    provider_id = serializers.ChoiceField(choices=list(monime.MOMO_PROVIDERS))
    phone = serializers.CharField(max_length=20)
    password = serializers.CharField(max_length=128, write_only=True, trim_whitespace=False)
    otp = serializers.CharField(max_length=20, required=False, allow_blank=True, write_only=True)
    idempotency_key = serializers.CharField(max_length=64)


class WithdrawalLinkInput(serializers.Serializer):
    provider_payout_id = serializers.CharField(max_length=100)


class WithdrawalViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """The hotel's own withdrawals. Hotel-level staff with payments.withdraw; never the platform administrator."""
    queryset = Withdrawal.objects.none()  # types the id in the API docs; get_queryset does the scoping
    serializer_class = WithdrawalSerializer
    permission_classes = PERMS
    permission_map = {"*": ("payments.withdraw",)}

    def get_throttles(self):
        if self.action == "create":  # the password is checked here, so guessing is limited like signing in
            self.throttle_scope = "auth"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def _tenant(self):
        user = self.request.user
        if user.tenant_id is None or user.branch_id:
            raise PermissionDenied("Withdrawals belong to the hotel's own administrator, at hotel level.")
        return user.tenant

    def get_queryset(self):
        return Withdrawal.objects.filter(tenant=self._tenant()).select_related("tenant", "requested_by") \
            .order_by("-created_at")

    def _run(self, fn, *args, status=200, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except BookingError as e:
            return error(e)
        except monime.MonimeError:
            return Response({"error": {"code": "provider_unavailable", "detail": "Monime could not be reached."}},
                            status=502)
        if isinstance(result, tuple):
            result, created = result
            status = status if created else 200
        return Response(WithdrawalSerializer(result).data, status=status)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        tenant = self._tenant()
        try:
            account = withdrawals.account_of(tenant)
        except BookingError as e:
            return Response({"enabled": False, "reason": str(e), "two_step": request.user.mfa_enabled})
        figures = withdrawals.balance(tenant, account)
        return Response({"enabled": True, "reason": "", "two_step": request.user.mfa_enabled,
                         **{k: str(v) for k, v in figures.items()}})

    def create(self, request):
        tenant = self._tenant()
        d = dict(valid(request, WithdrawalInput))
        password, otp = d.pop("password"), d.pop("otp", "")
        if not request.user.check_password(password):
            log_action("withdrawal.wrong_password", request=request, tenant=tenant)
            return Response({"error": {"code": "password_invalid", "detail": "That password is not right."}},
                            status=403)
        refused = second_factor_error(request.user, otp)
        if refused is not None:
            refused.status_code = 429 if refused.status_code == 429 else 403  # 401 would read as "signed out"
            return refused
        return self._run(withdrawals.request_withdrawal, tenant, user=request.user, request=request, status=201, **d)

    @action(detail=True, methods=["post"])
    def sync(self, request, pk=None):
        return self._run(withdrawals.sync, self.get_object())

    @action(detail=True, methods=["post"])
    def link(self, request, pk=None):
        d = valid(request, WithdrawalLinkInput)
        return self._run(withdrawals.link, self.get_object(), d["provider_payout_id"], user=request.user,
                         request=request)
