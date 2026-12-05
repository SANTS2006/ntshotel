from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tenants.models import Branch, Tenant

from . import changes, payment_options, services
from .models import Guest, Reservation
from .serializers import (ChangeSerializer, GuestChangeSerializer, OnlineBookingSerializer, QuoteSerializer,
                          ReservationSerializer)
from .terms import booking_terms
from .views import _err


def _customer_of(request, slug):
    user = request.user
    tenant = get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)
    if not user.is_customer or user.tenant_id != tenant.pk or not user.email_verified:
        raise PermissionDenied("A verified customer account of this hotel is required.")
    return user, tenant


def _items(data):
    items = [{"room": i["room"], "bed": i.get("bed")} for i in data["items"]]
    if len({i["room"].branch_id for i in items}) != 1:
        raise services.BookingError("All rooms must belong to the same branch.")
    return items


class OnlineQuoteView(APIView):
    """The price line by line, and the terms, before anything is booked."""

    def post(self, request, slug):
        user, tenant = _customer_of(request, slug)
        s = QuoteSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            option = _option(tenant, d)
            deposit, rate_discount = payment_options.rules(tenant, option)
            items = _items(d)
            with transaction.atomic():
                services.validate_dates(d["check_in"], d["check_out"])
                rooms = {i["room"].pk: i["room"] for i in items}
                price = services.price_items(
                    tenant=tenant, rooms=rooms, items=items, check_in=d["check_in"], check_out=d["check_out"],
                    online=True, promo_code=d.get("promo_code", ""), package_id=d.get("package"),
                    rate_discount=rate_discount)
        except services.BookingError as e:
            return _err(e)
        online_pay = bool(tenant.settings.get("online_payments_enabled")) and option != payment_options.PAY_AT_HOTEL
        due = services._money(price["total"] * deposit / 100) if 0 < deposit < 100 else price["total"]
        return Response({
            "currency": tenant.currency, "nights": (d["check_out"] - d["check_in"]).days,
            "rooms": [{"title": f"{i['room'].category.name}, room {i['room'].number}"
                       + (f", bed {i['bed'].label}" if i.get("bed") else ""),
                       "nights": [{"date": day, "rate": rate} for day, rate in sorted(i["rates"].items())],
                       "amount": str(sum((Decimal(x) for x in i["rates"].values()), Decimal("0.00")))}
                      for i in items],
            "package": {"name": price["package"].name, "amount": str(price["package_amount"])}
            if price["package"] else None,
            "discount": str(price["discount"]), "tax_rate": str(price["tax_rate"]), "tax": str(price["tax"]),
            "total": str(price["total"]), "pay_now": str(due) if online_pay else None,
            "payment_option": option,
            "payment_options": [{"code": o, "label": payment_options.LABELS[o]}
                                for o in payment_options.available(tenant)] if payment_options.chosen_by_hotel(tenant)
            else [],
            "terms": booking_terms(tenant, option)})


class OnlineBookingView(APIView):
    """Verified customer books online. Inventory is held for a short window pending payment."""

    def post(self, request, slug):
        user, tenant = _customer_of(request, slug)
        s = OnlineBookingSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            option = _option(tenant, d)
        except services.BookingError as e:
            return _err(e)
        terms = booking_terms(tenant, option)
        if d["terms_version"] != terms["version"]:
            return _err(services.AvailabilityConflict("The booking terms changed. Read them again before confirming."))
        try:
            items = _items(d)
        except services.BookingError as e:
            return _err(e)
        branch = Branch.objects.get(pk=items[0]["room"].branch_id)
        guest, _ = Guest.objects.get_or_create(
            tenant=tenant, user=user,
            defaults={"branch": branch, "full_name": user.full_name, "email": user.email, "phone": user.phone})
        try:
            with transaction.atomic():
                res = services.create_reservation(
                    tenant=tenant, branch=branch, guest=guest, items=items, check_in=d["check_in"],
                    check_out=d["check_out"], adults=d["adults"], children=d["children"], source="online",
                    user=user, request=request, special_requests=d.get("special_requests", ""), online=True,
                    promo_code=d.get("promo_code", ""), package_id=d.get("package"), payment_option=option)
                if res.total != d["expected_total"]:  # rolls the booking back
                    raise services.AvailabilityConflict("The price changed. Check it again before confirming.")
                res.accepted_terms = {"at": timezone.now().isoformat(), "total": str(res.total), **terms}
                res.save(update_fields=["accepted_terms", "updated_at"])
        except services.BookingError as e:
            return _err(e)
        return Response(ReservationSerializer(res).data, status=status.HTTP_201_CREATED)


class MyBookingsView(APIView):
    """A customer's own bookings only, filtered by their guest profile (never by client-supplied ids)."""

    def get(self, request):
        if not request.user.is_customer:
            return Response({"error": {"code": "forbidden", "detail": "Customers only."}}, status=403)
        qs = Reservation.objects.filter(tenant=request.user.tenant, guest__user=request.user) \
            .select_related("guest__user").prefetch_related("allocations__room", "allocations__bed").order_by("-created_at")
        return Response(ReservationSerializer(qs, many=True).data)


def _option(tenant, data):
    offered = payment_options.available(tenant)
    if not offered:
        raise services.BookingError("This hotel is not taking online bookings at the moment.")
    option = data.get("payment_option") or offered[0]
    if option not in offered:
        raise services.BookingError("That way of paying is not offered.")
    return option


def _own_booking(request, pk):
    """Looked up by the signed-in customer's own hotel and guest profile, so another booking's id finds nothing."""
    if not (request.user.is_customer and request.user.email_verified):
        raise PermissionDenied("Verified customers only.")
    return get_object_or_404(Reservation.objects.select_related("tenant", "branch", "guest"), pk=pk,
                             tenant=request.user.tenant, guest__user=request.user)


def _wanted(res, data):
    return {name: data.get(name, getattr(res, name)) for name in ("check_in", "check_out", "adults", "children")}


class MyBookingChangeQuoteView(APIView):
    """GET says whether the guest may change this booking; POST prices a change without making it."""

    def get(self, request, pk):
        res = _own_booking(request, pk)
        reason = changes.guest_block(res)
        return Response({"allowed": not reason, "reason": reason, "check_in": res.check_in, "check_out": res.check_out,
                         "adults": res.adults, "children": res.children})

    def post(self, request, pk):
        res = _own_booking(request, pk)
        s = ChangeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            out = changes.quote(res, by_guest=True, **_wanted(res, s.validated_data))
        except services.BookingError as e:
            return _err(e)
        return Response({k: str(v) for k, v in out.items()})


class MyBookingChangeView(APIView):
    def post(self, request, pk):
        res = _own_booking(request, pk)
        s = GuestChangeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            res = changes.change(res, by_guest=True, expected_total=d["expected_total"], user=request.user,
                                 request=request, **_wanted(res, d))
        except services.BookingError as e:
            return _err(e)
        return Response(ReservationSerializer(res).data)


class MyBookingCancelView(APIView):
    """A customer cancels their own booking. GET shows the cost first; the fee is decided by hotel policy."""

    def _booking(self, request, pk):
        if not (request.user.is_customer and request.user.email_verified):
            raise PermissionDenied("Verified customers only.")
        return get_object_or_404(Reservation, pk=pk, tenant=request.user.tenant, guest__user=request.user)

    def get(self, request, pk):
        quote = services.cancellation_quote(self._booking(request, pk))
        return Response({k: str(v) for k, v in quote.items()})

    def post(self, request, pk):
        res = self._booking(request, pk)
        try:
            res = services.cancel_reservation(res, user=request.user, request=request, reason="Cancelled by guest")
        except services.BookingError as e:
            return _err(e)
        return Response(ReservationSerializer(res).data)
