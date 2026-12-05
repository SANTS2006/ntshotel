"""Group bookings: one organiser, several rooms, a rooming list and one payment shared out between the rooms."""
import csv
import hashlib
import io
import secrets
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.audit_logs.service import log_action
from apps.core.api import PERMS, error, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import scope_queryset
from apps.marketing.models import CorporateAccount
from apps.payments import services as payments
from apps.payments.models import Payment
from apps.reports.export import _safe_cell
from apps.rooms.models import Bed, Room

from . import emails, services
from .models import BookingActivity, GroupBooking, Guest, Reservation

BookingError = services.BookingError
MAX_ROOMS = 50
GONE = (Reservation.Status.CANCELLED, Reservation.Status.EXPIRED, Reservation.Status.NO_SHOW,
        Reservation.Status.REFUNDED)


# ---------------------------------------------------------------- services
def _book_rooms(group, rooms, check_in, check_out, *, user, request):
    """One reservation per room or bed. All the rooms are locked first, in the order single bookings use."""
    ids = sorted({r["room"].pk for r in rooms})
    if any(r["room"].branch_id != group.branch_id for r in rooms):
        raise BookingError("All rooms must belong to the same branch as the group.")
    list(Room.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    made = []
    for row in rooms:
        guest = row.get("guest")
        if guest is None:
            name = row.get("guest_name", "").strip()
            guest = (Guest.objects.create(tenant=group.tenant, branch=group.branch, full_name=name)
                     if name else group.organiser)
        try:
            res = services.create_reservation(
                tenant=group.tenant, branch=group.branch, guest=guest,
                items=[{"room": row["room"], "bed": row.get("bed")}], check_in=check_in, check_out=check_out,
                adults=row.get("adults", 1), children=row.get("children", 0), source=Reservation.Source.GROUP,
                user=user, request=request, corporate_account=group.corporate_account, notify_guest=False)
        except BookingError as exc:
            raise type(exc)(f"Room {row['room'].number}: {exc}") from exc
        res.group = group
        res.save(update_fields=["group", "updated_at"])
        made.append(res)
    return made


@transaction.atomic
def create_group(*, tenant, branch, organiser, name, check_in, check_out, rooms, kind=GroupBooking.Kind.FAMILY,
                 corporate_account=None, notes="", user=None, request=None):
    if organiser.tenant_id != tenant.pk:
        raise BookingError("Invalid organiser.")
    if not rooms:
        raise BookingError("Select at least one room.")
    if len(rooms) > MAX_ROOMS:
        raise BookingError(f"A group booking can hold up to {MAX_ROOMS} rooms.")
    group = GroupBooking.objects.create(
        tenant=tenant, branch=branch, reference="GR-" + secrets.token_hex(4).upper(), name=name, kind=kind,
        organiser=organiser, corporate_account=corporate_account, check_in=check_in, check_out=check_out,
        notes=notes, created_by=user)
    _book_rooms(group, rooms, check_in, check_out, user=user, request=request)
    log_action("group.created", request=request, user=user, tenant=tenant, branch=branch, resource=group,
               new={"reference": group.reference, "rooms": len(rooms)})
    emails.group_confirmed(group)
    return group


@transaction.atomic
def add_rooms(group, rooms, *, user=None, request=None):
    group = GroupBooking.objects.select_for_update().get(pk=group.pk)
    if group.reservations.exclude(status__in=GONE).count() + len(rooms) > MAX_ROOMS:
        raise BookingError(f"A group booking can hold up to {MAX_ROOMS} rooms.")
    _book_rooms(group, rooms, group.check_in, group.check_out, user=user, request=request)
    log_action("group.rooms_added", request=request, user=user, tenant=group.tenant, branch=group.branch,
               resource=group, new={"rooms": len(rooms)})
    emails.group_confirmed(group)
    return group


@transaction.atomic
def assign_guest(group, reservation_id, *, guest=None, guest_name="", user=None, request=None):
    """Who is sleeping in a room, until that guest has checked in."""
    res = group.reservations.select_for_update().filter(pk=reservation_id).first()
    if res is None:
        raise BookingError("That booking is not part of this group.")
    if res.status not in services.CANCELLABLE:
        raise BookingError("The guest can only be changed before check-in.")
    if guest is None:
        if not guest_name.strip():
            raise BookingError("Give a guest or a name.")
        guest = Guest.objects.create(tenant=group.tenant, branch=group.branch, full_name=guest_name.strip())
    old = str(res.guest_id)
    res.guest = guest
    res.save(update_fields=["guest", "updated_at"])
    BookingActivity.objects.create(tenant=res.tenant, reservation=res, action="guest_changed", user=user,
                                   from_status=res.status, to_status=res.status)
    log_action("reservation.guest_changed", request=request, user=user, tenant=res.tenant, branch=res.branch,
               resource=res, previous={"guest": old}, new={"guest": str(guest.pk)})
    return group


@transaction.atomic
def pay_group(group, amount, method, *, user, idempotency_key, external_reference="", request=None):
    """Share one payment out between the rooms that still owe money, oldest booking first."""
    group = GroupBooking.objects.select_for_update().get(pk=group.pk)
    amount = Decimal(amount)
    prefix = "grp:" + hashlib.sha256(f"{group.pk}:{idempotency_key}".encode()).hexdigest()[:40] + ":"
    done = list(Payment.objects.filter(tenant=group.tenant, idempotency_key__startswith=prefix))
    if done:
        if sum(p.amount for p in done) != amount:
            raise BookingError("Idempotency key was already used for a different payment.")
        return group, False
    if amount <= 0:
        raise BookingError("Payment must be positive.")
    members = list(group.reservations.select_for_update().order_by("created_at", "pk"))
    due = [(r, payments.owed(r)) for r in members]
    total = sum((d for _, d in due), Decimal("0"))
    if amount > total:
        raise BookingError(f"The group only owes {total}.")
    left = amount
    for number, (res, owes) in enumerate(due):
        part = min(left, owes)
        if part <= 0:
            continue
        payments.record_manual_payment(res, part, method, user=user, idempotency_key=f"{prefix}{number}",
                                       external_reference=external_reference, request=request)
        left -= part
    return group, True


@transaction.atomic
def cancel_group(group, *, user=None, request=None, reason="", waive_fee=False):
    """Cancel every room not yet checked in; each gets the hotel's usual fee."""
    group = GroupBooking.objects.select_for_update().get(pk=group.pk)
    open_rooms = list(group.reservations.filter(status__in=services.CANCELLABLE).order_by("pk"))
    if not open_rooms:
        raise BookingError("There is nothing left to cancel.")
    fees = Decimal("0.00")
    for res in open_rooms:
        fees += services.cancel_reservation(res, user=user, request=request, reason=reason, waive_fee=waive_fee,
                                            notify_guest=False).cancellation_fee
    emails.group_cancelled(group, len(open_rooms), fees)
    return group


# ---------------------------------------------------------------- rooming list
def rooming_list(group):
    rows = []
    members = group.reservations.select_related("guest", "tenant").prefetch_related(
        "allocations__room", "allocations__bed").order_by("created_at", "pk")
    for res in members:
        held = [a for a in res.allocations.all() if a.is_active] or list(res.allocations.all())[-1:]
        rows.append({
            "reservation": res.pk, "reference": res.reference, "status": res.status,
            "room": ", ".join(a.room.number for a in held),
            "bed": ", ".join(a.bed.label for a in held if a.bed),
            "guest": res.guest_id, "guest_name": res.guest.full_name, "phone": res.guest.phone,
            "adults": res.adults, "children": res.children, "check_in": res.check_in, "check_out": res.check_out,
            "total": res.total, "paid": res.amount_paid, "owed": payments.owed(res),
        })
    return rows


def rooming_csv(group):
    buf = io.StringIO()
    out = csv.writer(buf)
    columns = ["room", "bed", "guest_name", "phone", "adults", "children", "check_in", "check_out", "reference", "status"]
    out.writerow([c.replace("_", " ") for c in columns])
    for row in rooming_list(group):
        out.writerow([_safe_cell(str(row[c])) for c in columns])
    return buf.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------- API
class GroupRoomInput(serializers.Serializer):
    room = TenantPrimaryKeyField(queryset=Room.objects.all())
    bed = TenantPrimaryKeyField(queryset=Bed.objects.all(), required=False, allow_null=True)
    guest = TenantPrimaryKeyField(queryset=Guest.objects.all(), required=False, allow_null=True)
    guest_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    adults = serializers.IntegerField(min_value=1, max_value=20, default=1)
    children = serializers.IntegerField(min_value=0, max_value=20, default=0)


class GroupCreateInput(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    kind = serializers.ChoiceField(choices=GroupBooking.Kind.choices, default=GroupBooking.Kind.FAMILY)
    organiser = TenantPrimaryKeyField(queryset=Guest.objects.all())
    corporate_account = TenantPrimaryKeyField(queryset=CorporateAccount.objects.all(), required=False, allow_null=True)
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    rooms = GroupRoomInput(many=True, allow_empty=False, max_length=MAX_ROOMS)


class GroupRoomsInput(serializers.Serializer):
    rooms = GroupRoomInput(many=True, allow_empty=False, max_length=MAX_ROOMS)


class GroupGuestInput(serializers.Serializer):
    reservation = serializers.UUIDField()
    guest = TenantPrimaryKeyField(queryset=Guest.objects.all(), required=False, allow_null=True)
    guest_name = serializers.CharField(max_length=200, required=False, allow_blank=True)


class GroupPaymentInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    method = serializers.ChoiceField(choices=["cash", "bank_transfer", "mobile_money", "card"])
    external_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    idempotency_key = serializers.CharField(max_length=64)


class GroupCancelInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    waive_fee = serializers.BooleanField(default=False)


class RoomingRow(serializers.Serializer):
    reservation = serializers.UUIDField()
    reference = serializers.CharField()
    status = serializers.CharField()
    room = serializers.CharField()
    bed = serializers.CharField()
    guest = serializers.UUIDField()
    guest_name = serializers.CharField()
    phone = serializers.CharField()
    adults = serializers.IntegerField()
    children = serializers.IntegerField()
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    total = serializers.DecimalField(max_digits=12, decimal_places=2)
    paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    owed = serializers.DecimalField(max_digits=12, decimal_places=2)


class GroupSerializer(serializers.ModelSerializer):
    organiser_name = serializers.CharField(source="organiser.full_name", read_only=True)
    rooms = serializers.IntegerField(source="room_count", read_only=True, default=None)

    class Meta:
        model = GroupBooking
        fields = ["id", "reference", "name", "kind", "organiser", "organiser_name", "corporate_account", "check_in",
                  "check_out", "notes", "rooms", "created_at"]
        read_only_fields = fields


class GroupDetailSerializer(GroupSerializer):
    rooming_list = serializers.SerializerMethodField()
    currency = serializers.CharField(source="tenant.currency", read_only=True)
    total = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()
    owed = serializers.SerializerMethodField()

    class Meta(GroupSerializer.Meta):
        fields = GroupSerializer.Meta.fields + ["currency", "total", "paid", "owed", "rooming_list"]
        read_only_fields = fields

    def to_representation(self, group):
        self._rows = rooming_list(group)
        group.room_count = sum(1 for r in self._rows if r["status"] not in GONE)
        return super().to_representation(group)

    def get_rooming_list(self, group) -> RoomingRow(many=True):
        return RoomingRow(self._rows, many=True).data

    def get_total(self, group) -> str:
        return str(sum((r["total"] for r in self._rows if r["status"] not in GONE), Decimal("0.00")))

    def get_paid(self, group) -> str:
        return str(sum((r["paid"] for r in self._rows), Decimal("0.00")))

    def get_owed(self, group) -> str:
        return str(sum((r["owed"] for r in self._rows), Decimal("0.00")))


class GroupViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = PERMS
    permission_map = {"list": ("reservations.view",), "retrieve": ("reservations.view",),
                      "rooming_list": ("reservations.view",), "payments": ("payments.record_cash",),
                      "*": ("reservations.manage",)}

    serializer_class = GroupDetailSerializer  # the list uses the short one

    def get_serializer_class(self):
        return GroupSerializer if self.action == "list" else GroupDetailSerializer

    def get_queryset(self):
        qs = GroupBooking.objects.select_related("organiser", "tenant").annotate(
            room_count=Count("reservations", filter=~Q(reservations__status__in=GONE))).order_by("-created_at")
        return scope_queryset(qs, self.request.user)

    def _detail(self, group, status=200):
        return Response(GroupDetailSerializer(group).data, status=status)

    def create(self, request):
        if request.user.tenant_id is None:
            return Response({"error": {"code": "forbidden", "detail": "Use a tenant account."}}, status=403)
        d = valid(request, GroupCreateInput)
        branch = d["rooms"][0]["room"].branch
        try:
            group = create_group(tenant=request.user.tenant, branch=branch, user=request.user, request=request, **d)
        except BookingError as e:
            return error(e)
        return self._detail(group, 201)

    def _run(self, fn, *args, **kwargs):
        try:
            return self._detail(fn(self.get_object(), *args, user=self.request.user, request=self.request, **kwargs))
        except BookingError as e:
            return error(e)

    @action(detail=True, methods=["post"], url_path="add-rooms")
    def add_rooms(self, request, pk=None):
        return self._run(add_rooms, valid(request, GroupRoomsInput)["rooms"])

    @action(detail=True, methods=["post"], url_path="assign-guest")
    def assign_guest(self, request, pk=None):
        d = valid(request, GroupGuestInput)
        return self._run(assign_guest, d.pop("reservation"), **d)

    @action(detail=True, methods=["post"])
    def payments(self, request, pk=None):
        d = valid(request, GroupPaymentInput)
        try:
            group, created = pay_group(self.get_object(), user=request.user, request=request, **d)
        except BookingError as e:
            return error(e)
        return self._detail(group, 201 if created else 200)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        d = valid(request, GroupCancelInput)
        if d["waive_fee"] and not request.user.has_role_permission("payments.refund"):
            return Response({"error": {"code": "forbidden", "detail": "You may not waive fees."}}, status=403)
        return self._run(cancel_group, **d)

    @action(detail=True, methods=["get"], url_path="rooming-list")
    def rooming_list(self, request, pk=None):
        group = self.get_object()
        resp = HttpResponse(rooming_csv(group), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="rooming-list-{group.reference}.csv"'
        return resp
