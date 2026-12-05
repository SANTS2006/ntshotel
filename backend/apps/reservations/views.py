from decimal import Decimal

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import HasTenantPermission, PasswordChangeNotPending
from apps.core.scoping import TenantScopedViewSet, scope_queryset
from apps.marketing import pricing
from apps.payments import services as payments
from apps.payments.serializers import BookingRefundSerializer, RefundInput
from apps.rooms.models import RoomCategory
from apps.tenants.models import Branch, Tenant

from . import changes, services
from .models import Guest, Reservation
from .serializers import (ActivitySerializer, AvailabilityQuerySerializer, CancelSerializer, ChangeSerializer,
                          GuestSerializer,
                          ReservationCreateSerializer, ReservationSerializer, SwapRoomSerializer)

PERMS = [IsAuthenticated, PasswordChangeNotPending, HasTenantPermission]


def _err(exc):
    code = 409 if isinstance(exc, services.AvailabilityConflict) else 400
    return Response({"error": {"code": "conflict" if code == 409 else "booking_error", "detail": str(exc)}}, status=code)


class GuestViewSet(TenantScopedViewSet):
    base_queryset = Guest.objects.select_related("user").order_by("full_name")
    serializer_class = GuestSerializer
    permission_classes = PERMS
    required_permission = {"list": "reservations.view", "retrieve": "reservations.view", "*": "reservations.manage"}
    http_method_names = ["get", "post", "patch", "head", "options"]  # guest records are never hard-deleted

    def get_queryset(self):
        qs = super().get_queryset().filter(anonymised_at__isnull=True)  # removed guests are not edited or reused
        q = self.request.query_params.get("search")
        if q:
            qs = qs.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q))
        return qs


class ReservationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = ReservationSerializer
    permission_classes = PERMS
    required_permission = {"list": "reservations.view", "retrieve": "reservations.view", "activity": "reservations.view",
                           "cancellation_quote": "reservations.view", "refunds": "reservations.view",
                           "swap_options": "reservations.view",
                           "*": "reservations.manage"}

    def get_queryset(self):
        qs = Reservation.objects.select_related("guest__user").prefetch_related("allocations__room", "allocations__bed") \
            .order_by("-created_at")
        qs = scope_queryset(qs, self.request.user)
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("reference"):
            qs = qs.filter(reference__iexact=p["reference"])
        search = p.get("search", "").strip()[:100]
        if search:
            qs = qs.filter(Q(reference__icontains=search) | Q(guest__full_name__icontains=search)
                           | Q(guest__phone__icontains=search) | Q(guest__email__icontains=search))
        for name, lookup in (("arriving_from", "check_in__gte"), ("arriving_to", "check_in__lte")):
            if p.get(name):
                try:
                    day = parse_date(p[name])
                except ValueError:
                    day = None
                if day is None:
                    raise ValidationError({name: "Use a date like 2026-01-31."})
                qs = qs.filter(**{lookup: day})
        return qs

    def create(self, request):
        user = request.user
        if user.tenant_id is None:
            return Response({"error": {"code": "forbidden", "detail": "Use a tenant account."}}, status=403)
        s = ReservationCreateSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        items = [{"room": i["room"], "bed": i.get("bed")} for i in d["items"]]
        branches = {i["room"].branch_id for i in items}
        if len(branches) != 1:
            return _err(services.BookingError("All rooms must belong to the same branch."))
        branch = Branch.objects.get(pk=branches.pop())
        try:
            res = services.create_reservation(
                tenant=user.tenant, branch=branch, guest=d["guest"], items=items, check_in=d["check_in"],
                check_out=d["check_out"], adults=d["adults"], children=d["children"], source=d["source"], user=user,
                request=request, special_requests=d.get("special_requests", ""),
                promo_code=d.get("promo_code", ""), package_id=d.get("package"),
                corporate_account=d.get("corporate_account"))
        except services.BookingError as e:
            return _err(e)
        return Response(ReservationSerializer(res).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        res = self.get_object()
        s = CancelSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self._release(services.cancel_reservation, res, s.validated_data)

    @action(detail=True, methods=["post"], url_path="no-show")
    def no_show(self, request, pk=None):
        res = self.get_object()
        s = CancelSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self._release(services.mark_no_show, res, s.validated_data)

    def _release(self, fn, res, data):
        if data["waive_fee"] and not self.request.user.has_role_permission("payments.refund"):
            return Response({"error": {"code": "forbidden", "detail": "You may not waive fees."}}, status=403)
        try:
            res = fn(res, user=self.request.user, request=self.request, reason=data.get("reason", ""),
                     waive_fee=data["waive_fee"])
        except services.BookingError as e:
            return _err(e)
        return Response(ReservationSerializer(res).data)

    def _change(self, fn, **extra):
        res = self.get_object()
        s = ChangeSerializer(data=self.request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        wanted = {name: d.get(name, getattr(res, name)) for name in ("check_in", "check_out", "adults", "children")}
        if "expected_total" in extra:
            extra["expected_total"] = d.get("expected_total")
        try:
            return fn(res, **wanted, **extra)
        except services.BookingError as e:
            return _err(e)

    @action(detail=True, methods=["post"], url_path="change-quote")
    def change_quote(self, request, pk=None):
        out = self._change(changes.quote)
        if isinstance(out, Response):
            return out
        return Response({k: str(v) for k, v in out.items()})

    @action(detail=True, methods=["post"])
    def change(self, request, pk=None):
        out = self._change(changes.change, expected_total=None, user=request.user, request=request)
        return out if isinstance(out, Response) else Response(ReservationSerializer(out).data)

    @action(detail=True, methods=["get"], url_path="swap-options")
    def swap_options(self, request, pk=None):
        try:
            return Response(changes.swap_options(self.get_object()))
        except services.BookingError as e:
            return _err(e)

    @action(detail=True, methods=["post"], url_path="swap-room")
    def swap_room(self, request, pk=None):
        res = self.get_object()
        s = SwapRoomSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            res = changes.swap_room(res, allocation_id=d["allocation"], room_id=d["room"].pk, bed_id=d.get("bed"),
                                    user=request.user, request=request)
        except services.BookingError as e:
            return _err(e)
        return Response(ReservationSerializer(self.get_object()).data)

    @action(detail=True, methods=["get"], url_path="cancellation-quote")
    def cancellation_quote(self, request, pk=None):
        quote = services.cancellation_quote(self.get_object(), no_show=request.query_params.get("no_show") == "true")
        return Response({k: str(v) for k, v in quote.items()})

    @action(detail=True, methods=["get", "post"])
    def refunds(self, request, pk=None):
        res = self.get_object()
        user = request.user
        allowed = user.has_role_permission("payments.refund") or (
            request.method == "GET" and user.has_role_permission("payments.view_all"))
        if not allowed:
            return Response({"error": {"code": "forbidden", "detail": "You may not handle refunds."}}, status=403)
        if request.method == "GET":
            return Response({"refundable": str(payments.refundable_amount(res)),
                             "refunds": BookingRefundSerializer(res.refunds.order_by("-created_at"), many=True).data})
        s = RefundInput(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            refund = payments.refund_booking(res, user=user, request=request, **s.validated_data)
        except services.BookingError as e:
            return _err(e)
        return Response(BookingRefundSerializer(refund).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def activity(self, request, pk=None):
        return Response(ActivitySerializer(self.get_object().activities.select_related("user"), many=True).data)


class PublicAvailabilityView(APIView):
    """Public availability search. Tenant comes from the URL slug (server-side), active tenants only."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        tenant = get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)
        s = AvailabilityQuerySerializer(data=request.query_params)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            services.validate_dates(d["check_in"], d["check_out"])
        except services.BookingError as e:
            return _err(e)
        category = branch = None
        if d.get("category"):
            category = get_object_or_404(RoomCategory, pk=d["category"], tenant=tenant)
        if d.get("branch"):
            branch = get_object_or_404(Branch, pk=d["branch"], tenant=tenant, is_active=True)
        private, shared = services.available_inventory(tenant=tenant, check_in=d["check_in"], check_out=d["check_out"],
                                                       adults=d["adults"], children=d["children"], branch=branch, category=category)
        nights = (d["check_out"] - d["check_in"]).days

        rules = pricing.rules_for(tenant, d["check_in"], d["check_out"])

        occupancy = {}

        def stay(room, bed=None):
            return sum(pricing.nightly(room, bed, d["check_in"], d["check_out"], rules, cache=occupancy).values())

        def row(room, beds=None):
            return {"id": str(room.id), "number": room.number, "name": room.name, "category": room.category.name,
                    "branch": str(room.branch_id), "price_per_night": str((stay(room) / nights).quantize(Decimal("0.01"))),
                    "stay_price": str(stay(room)), "nights": nights,
                    "max_adults": room.max_adults, "max_children": room.max_children,
                    **({"free_beds": [{"id": str(b.id), "label": b.label, "bed_type": b.bed_type,
                                    "stay_price": str(stay(room, b))} for b in beds]} if beds is not None else {})}
        return Response({"currency": tenant.currency, "rooms": [row(r) for r in private],
                         "shared_rooms": [row(r, b) for r, b in shared]})
