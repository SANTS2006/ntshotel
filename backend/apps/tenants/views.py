from decimal import Decimal

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.api import PERMS
from apps.core.permissions import HasTenantPermission, IsPlatformAdmin, PasswordChangeNotPending
from apps.core.scoping import TenantScopedViewSet
from apps.reservations.services import cancellation_policy

from .models import Branch, Department, Tenant
from .settings_api import HotelSettingsView  # noqa: F401
from .serializers import (BranchSerializer, DepartmentSerializer, PublicTenantSerializer, TenantOnboardSerializer,
                          TenantSerializer, PaymentAccountInput)
from .services import onboard_tenant


class MonimeCredentialsInput(serializers.Serializer):
    space_id = serializers.CharField(max_length=100)
    access_token = serializers.CharField(max_length=500, write_only=True, trim_whitespace=True)
    webhook_secret = serializers.CharField(max_length=500, write_only=True, trim_whitespace=True)


class ReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class TenantViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Platform-admin only: register, inspect, edit, suspend/activate hotels."""
    queryset = Tenant.objects.all().order_by("-created_at")
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "list":  # deleted hotels have their own list
            return qs.filter(status=Tenant.Status.DELETED) if self.request.query_params.get("deleted") else qs.exclude(status=Tenant.Status.DELETED)
        return qs
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_serializer_class(self):
        return TenantOnboardSerializer if self.action == "create" else TenantSerializer

    def create(self, request):
        ser = TenantOnboardSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        plan = d.pop("plan", None)
        admin = {k: d.pop(k) for k in ("admin_name", "admin_email", "admin_phone") if k in d}
        try:
            tenant, _ = onboard_tenant(data=d, admin_name=admin["admin_name"], admin_email=admin["admin_email"],
                                       admin_phone=admin.get("admin_phone", ""), request=request)
        except ValueError as e:
            return Response({"error": {"code": "invalid", "detail": {"slug": [str(e)]}}}, status=400)
        if plan:  # a plan starts the free trial; no plan leaves the hotel unlimited until one is set
            from .billing import assign_plan
            assign_plan(tenant, plan, user=request.user, admin_email=admin["admin_email"])
        return Response(TenantSerializer(tenant).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        before = TenantSerializer(serializer.instance).data
        obj = serializer.save()
        log_action("tenant.updated", request=self.request, tenant=obj, resource=obj, previous=before, new=serializer.data)

    def _set_status(self, request, pk, new_status):
        from .company import change_status
        tenant = get_object_or_404(Tenant, pk=pk)
        reason = str(request.data.get("reason", ""))
        return Response(TenantSerializer(change_status(tenant, new_status, reason=reason, user=request.user, request=request)).data)

    @action(detail=True, methods=["post"], url_path="payment-account")
    def payment_account(self, request, pk=None):
        """Which Monime financial account is this hotel's, and what may be sent out of it."""
        tenant = get_object_or_404(Tenant, pk=pk)
        s = PaymentAccountInput(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        account = d["financial_account_id"]
        if account and Tenant.objects.filter(settings__monime_financial_account_id=account).exclude(pk=tenant.pk).exists():
            return Response({"error": {"code": "invalid", "detail": {"financial_account_id": [
                "That account already belongs to another hotel."]}}}, status=400)
        if not account and (d["payouts_enabled"] or d["withdrawals_enabled"]):
            return Response({"error": {"code": "invalid", "detail": {"financial_account_id": [
                "Give the hotel's account before switching on payouts or withdrawals."]}}}, status=400)
        keys = ("monime_financial_account_id", "monime_payouts_enabled", "monime_withdrawals_enabled")
        before = {k: tenant.settings.get(k) for k in keys}
        after = dict(zip(keys, (account, d["payouts_enabled"], d["withdrawals_enabled"])))
        tenant.settings = {**tenant.settings, **after}
        tenant.save(update_fields=["settings", "updated_at"])
        log_action("tenant.payment_account_changed", request=request, tenant=tenant, resource=tenant,
                   previous=before, new=after)
        return Response(TenantSerializer(tenant).data)

    @extend_schema(request=ReasonInput, responses=TenantSerializer)
    @action(detail=True, methods=["post"])
    def suspend(self, request, pk=None):
        return self._set_status(request, pk, Tenant.Status.SUSPENDED)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        return self._set_status(request, pk, Tenant.Status.ACTIVE)

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        return self._set_status(request, pk, Tenant.Status.DEACTIVATED)

    def _money_staff(self, request):
        if request.user.platform_role not in ("super", "finance"):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("Only a super or finance administrator may manage a hotel's Monime credentials.")

    @extend_schema(request=MonimeCredentialsInput, responses={200: dict})
    @action(detail=True, methods=["get", "post", "delete"], url_path="monime-credentials")
    def monime_credentials(self, request, pk=None):
        """This hotel's own Monime space. GET shows its state, never a secret; POST sets or rotates; DELETE returns the hotel to the shared account."""
        from . import monime_creds
        tenant = get_object_or_404(Tenant, pk=pk)
        if request.method == "GET":
            return Response(monime_creds.summary(tenant))
        self._money_staff(request)
        if request.method == "DELETE":
            monime_creds.remove(tenant, user=request.user, request=request)
        else:
            s = MonimeCredentialsInput(data=request.data)
            s.is_valid(raise_exception=True)
            d = s.validated_data
            monime_creds.save(tenant, space_id=d["space_id"], token=d["access_token"], webhook_secret=d["webhook_secret"], user=request.user, request=request)
        return Response(monime_creds.summary(tenant))

    @extend_schema(request=None, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="monime-credentials/check")
    def monime_check(self, request, pk=None):
        from . import monime_creds
        self._money_staff(request)
        tenant = get_object_or_404(Tenant, pk=pk)
        if not hasattr(tenant, "monime_credentials"):
            return Response({"error": {"code": "invalid", "detail": "This hotel uses the shared Monime account."}}, status=400)
        monime_creds.check(tenant, user=request.user, request=request)
        return Response(monime_creds.summary(tenant))

    @extend_schema(responses={200: dict})
    @action(detail=True, methods=["get"])
    def overview(self, request, pk=None):
        """Everything about one hotel in one place: its administrators, size, plan, money and recent activity."""
        from django.db.models import Sum
        from apps.accounts.models import User
        from apps.audit_logs.models import AuditLog
        from apps.payments.models import Payment, Withdrawal
        from apps.rooms.models import Room
        from . import billing
        from .models import BillingInvoice
        t = get_object_or_404(Tenant, pk=pk)
        people = User.objects.filter(tenant=t)
        sub = getattr(t, "subscription", None)
        total = lambda qs: str(qs.aggregate(s=Sum("amount"))["s"] or 0)  # noqa: E731
        return Response({
            "hotel": TenantSerializer(t).data, "status_reason": t.status_reason,
            "administrators": list(people.filter(role__code="tenant_admin").values("full_name", "email", "is_active")),
            "counts": {"staff": people.filter(is_customer=False).count(), "customers": people.filter(is_customer=True).count(),
                       "branches": Branch.objects.filter(tenant=t).count(), "rooms": Room.objects.filter(tenant=t).count()},
            "subscription": {"plan": sub.plan.name, "status": sub.status, "period_end": sub.period_end, "price": str(sub.price), "currency": sub.plan.currency,
                             "usage": billing.usage(t), "limits": {k: getattr(sub.plan, f"max_{k}") for k in ("rooms", "branches", "staff")}} if sub else None,
            "invoices": list(BillingInvoice.objects.filter(tenant=t)[:6].values("number", "amount", "currency", "status", "due_on")),
            "finance": {"guest_payments_received": total(Payment.objects.filter(tenant=t, status="completed")),
                        "withdrawn": total(Withdrawal.objects.filter(tenant=t, status="completed")),
                        "note": "The hotel's own money. It is not platform revenue."},
            "status_history": [{"from": r.from_status, "to": r.to_status, "reason": r.reason, "at": r.created_at} for r in t.status_history.all()[:10]],
            "activity": list(AuditLog.objects.filter(tenant=t).order_by("-created_at").values("action", "created_at")[:10]),
        })

    @extend_schema(request=ReasonInput, responses=TenantSerializer)
    @action(detail=True, methods=["post"], url_path="delete")
    def soft_delete(self, request, pk=None):
        """Remove a hotel from use. Its data and money records stay, and it can be restored."""
        return self._set_status(request, pk, Tenant.Status.DELETED)

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        if get_object_or_404(Tenant, pk=pk).status != Tenant.Status.DELETED:
            return Response({"error": {"code": "invalid", "detail": "Only a deleted hotel can be restored."}}, status=400)
        return self._set_status(request, pk, Tenant.Status.ACTIVE)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        rows = get_object_or_404(Tenant, pk=pk).status_history.select_related("by")
        return Response([{"from": r.from_status, "to": r.to_status, "reason": r.reason, "by": r.by.email if r.by else "", "at": r.created_at} for r in rows])


class PurgeInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    confirm_slug = serializers.CharField(max_length=60)


class DeletedTenantViewSet(TenantViewSet):
    """The deleted hotels, for restoring or, much later and only by a super administrator, permanent erasure."""

    @extend_schema(request=PurgeInput, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="purge")
    def purge(self, request, pk=None):
        d = PurgeInput(data=request.data)
        d.is_valid(raise_exception=True)
        from . import company
        return Response(company.purge(self.get_object(), user=request.user, request=request, **d.validated_data))

    def get_queryset(self):
        return Tenant.objects.filter(status=Tenant.Status.DELETED).order_by("-deleted_at")


class PublicTenantView(APIView):
    """Public hotel profile by slug; tenant is resolved server-side from the URL, active tenants only."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        tenant = get_object_or_404(Tenant, slug=slug)
        if tenant.status != Tenant.Status.ACTIVE:
            # a visitor is told only that it is unavailable: no reason, no money, no other detail
            gone = tenant.status == Tenant.Status.DELETED
            return Response({"slug": tenant.slug, "unavailable": "deleted" if gone else "suspended",
                             "name": "" if gone else tenant.name, "contact_email": "" if gone else tenant.contact_email,
                             "contact_phone": "" if gone else tenant.contact_phone}, status=200)
        return Response(PublicTenantSerializer(tenant, context={"request": request}).data)


class BranchViewSet(TenantScopedViewSet):
    base_queryset = Branch.objects.all().order_by("name")
    serializer_class = BranchSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, HasTenantPermission]
    required_permission = {"list": "rooms.view", "retrieve": "rooms.view", "*": "branches.manage"}

    def perform_create(self, serializer):
        from .billing import check_limit
        check_limit(self.request.user.tenant, "branches")
        super().perform_create(serializer)


class DepartmentViewSet(TenantScopedViewSet):
    base_queryset = Department.objects.all().order_by("name")
    serializer_class = DepartmentSerializer
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, HasTenantPermission]
    required_permission = {"list": "rooms.view", "retrieve": "rooms.view", "*": "staff.manage"}


class CancellationPolicyInput(serializers.Serializer):
    free_days = serializers.IntegerField(min_value=0, max_value=365, help_text="Free until this many days before arrival")
    fee_percent = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal("0"), max_value=Decimal("100"))
    no_show_fee_percent = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal("0"),
                                                   max_value=Decimal("100"))


class HotelPolicyView(APIView):
    """The hotel's cancellation and no-show terms. Hotel-level staff with settings.manage change them."""
    permission_classes = PERMS
    permission_map = {"*": ("settings.manage", "reservations.view")}

    def get(self, request):
        if request.user.tenant_id is None:
            raise PermissionDenied("Use a hotel account.")
        policy = cancellation_policy(request.user.tenant)
        return Response({k: str(v) for k, v in policy.items()})

    def put(self, request):
        if (request.user.tenant_id is None or request.user.branch_id
                or not request.user.has_role_permission("settings.manage")):
            raise PermissionDenied("Policies are managed at hotel level.")
        s = CancellationPolicyInput(data=request.data)
        s.is_valid(raise_exception=True)
        tenant = request.user.tenant
        previous = tenant.settings.get("cancellation_policy")
        tenant.settings = {**tenant.settings, "cancellation_policy": {k: str(v) for k, v in s.validated_data.items()}}
        tenant.save(update_fields=["settings", "updated_at"])
        log_action("tenant.policy_changed", request=request, tenant=tenant, resource=tenant,
                   previous={"cancellation_policy": previous}, new=tenant.settings["cancellation_policy"])
        return Response(tenant.settings["cancellation_policy"])

