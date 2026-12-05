from io import BytesIO

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.renderPDF import draw
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A6
from reportlab.pdfgen import canvas
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.core.permissions import PasswordChangeNotPending
from apps.core.scoping import TenantScopedViewSet, scope_queryset
from apps.reservations.views import _err
from apps.rooms.models import Room
from apps.tenants.models import Tenant

from . import services
from .models import HousekeepingTask, MaintenanceTicket, QRCode, Service, ServiceRequest
from .serializers import (AssignSerializer, HousekeepingTaskSerializer, InspectSerializer, NotesSerializer,
                          QRCodeSerializer, RequestInputSerializer, ServiceRequestSerializer, ServiceSerializer,
                          StatusSerializer, TicketCloseSerializer, TicketSerializer, TicketUpdateSerializer)


class AnyOf(BasePermission):
    """view.permission_map = {action: (codenames...), "*": (...)}; any one codename is enough. Deny by default."""

    def has_permission(self, request, view):
        allowed = view.permission_map.get(view.action, view.permission_map.get("*", ()))
        return any(request.user.has_role_permission(c) for c in allowed)


PERMS = [IsAuthenticated, PasswordChangeNotPending, AnyOf]


def _data(request, cls):
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return s.validated_data


def _do(fn, serializer_cls, *args, **kwargs):
    try:
        return Response(serializer_cls(fn(*args, **kwargs)).data)
    except services.BookingError as e:
        return _err(e)


def _branch_for(user, data_branch, room):
    """Branch comes from the room if given, else the user's own branch, else the (tenant-validated) payload."""
    branch = room.branch if room else (user.branch or data_branch)
    if branch is None:
        raise ValidationError({"branch": "This field is required."})
    if user.branch_id and branch.pk != user.branch_id:
        raise PermissionDenied("Not your branch.")
    return branch


class HousekeepingViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = HousekeepingTaskSerializer
    permission_classes = PERMS
    permission_map = {"create": ("housekeeping.manage",), "assign": ("housekeeping.manage",),
                      "inspect": ("housekeeping.manage",), "*": ("housekeeping.manage", "housekeeping.work")}

    def get_queryset(self):
        qs = scope_queryset(HousekeepingTask.objects.select_related("room").order_by("status", "-created_at"), self.request.user)
        if not self.request.user.has_role_permission("housekeeping.manage"):
            qs = qs.filter(assigned_to=self.request.user)  # staff see only their own work
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    def create(self, request):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        task = services.ensure_task(d["room"], instructions=d.get("instructions", ""), priority=d.get("priority", "normal"))
        return Response(self.get_serializer(task).data, status=201)

    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        d = _data(request, AssignSerializer)
        return _do(services.assign_task, HousekeepingTaskSerializer, self.get_object(), d["assignee"], user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return _do(services.start_task, HousekeepingTaskSerializer, self.get_object(), user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        d = _data(request, NotesSerializer)
        return _do(services.complete_cleaning, HousekeepingTaskSerializer, self.get_object(), user=request.user,
                   notes=d["notes"], request=request)

    @action(detail=True, methods=["post"])
    def inspect(self, request, pk=None):
        d = _data(request, InspectSerializer)
        return _do(services.inspect_task, HousekeepingTaskSerializer, self.get_object(), d["passed"], user=request.user,
                   notes=d["notes"], request=request)


class MaintenanceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = TicketSerializer
    permission_classes = PERMS
    permission_map = {"create": ("maintenance.report", "maintenance.manage"), "update_ticket": ("maintenance.manage",),
                      "start": ("maintenance.manage", "maintenance.work"), "close": ("maintenance.manage", "maintenance.work"),
                      "*": ("maintenance.manage", "maintenance.work", "maintenance.report")}

    def get_queryset(self):
        u = self.request.user
        qs = scope_queryset(MaintenanceTicket.objects.select_related("room").order_by("-created_at"), u)
        if not u.has_role_permission("maintenance.manage"):
            from django.db.models import Q
            qs = qs.filter(Q(assigned_to=u) | Q(reported_by=u))
        return qs

    def create(self, request):
        if request.user.tenant_id is None:
            raise PermissionDenied("Use a hotel account.")
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        room = d.get("room")
        try:
            ticket = services.report_fault(
                tenant=request.user.tenant, branch=_branch_for(request.user, d.get("branch"), room), user=request.user,
                category=d["category"], description=d["description"], room=room, location=d.get("location", ""),
                priority=d.get("priority", "normal"), image=d.get("image"), request=request)
        except services.BookingError as e:
            return _err(e)
        return Response({**self.get_serializer(ticket).data,
                         "affected_reservations": services.affected_reservations(ticket)}, status=201)

    @action(detail=True, methods=["post"], url_path="update")
    def update_ticket(self, request, pk=None):
        d = _data(request, TicketUpdateSerializer)
        return _do(services.update_ticket, TicketSerializer, self.get_object(), user=request.user, request=request, **d)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        ticket = self.get_object()
        self._own_or_manager(ticket)
        return _do(services.start_ticket, TicketSerializer, ticket, user=request.user, request=request)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        ticket = self.get_object()
        self._own_or_manager(ticket)
        d = _data(request, TicketCloseSerializer)
        if d["cancelled"] and not request.user.has_role_permission("maintenance.manage"):
            raise PermissionDenied("Only a maintenance manager can cancel a ticket.")
        return _do(services.close_ticket, TicketSerializer, ticket, user=request.user, request=request, **d)

    def _own_or_manager(self, ticket):
        u = self.request.user
        if not u.has_role_permission("maintenance.manage") and ticket.assigned_to_id != u.pk:
            raise PermissionDenied("This ticket is not assigned to you.")


class ServiceViewSet(TenantScopedViewSet):
    base_queryset = Service.objects.all().order_by("category", "name")
    serializer_class = ServiceSerializer
    permission_classes = PERMS
    permission_map = {"list": ("orders.manage", "restaurant.manage", "settings.manage", "checkin.manage"),
                      "retrieve": ("orders.manage", "restaurant.manage", "settings.manage", "checkin.manage"),
                      "*": ("restaurant.manage", "settings.manage")}

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.user.tenant)  # catalogue is hotel-wide, not per branch

    def perform_update(self, serializer):
        if self.request.user.branch_id:
            raise PermissionDenied("The service catalogue is managed at hotel level.")
        serializer.save()

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])


class ServiceRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = ServiceRequestSerializer
    permission_classes = PERMS
    permission_map = {"*": ("orders.manage", "checkin.manage")}

    def get_queryset(self):
        qs = scope_queryset(ServiceRequest.objects.select_related("room").prefetch_related("items__service")
                            .order_by("-created_at"), self.request.user)
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    def create(self, request):
        d = _data(request, RequestInputSerializer)
        room = get_object_or_404(scope_queryset(Room.objects.all(), request.user), pk=d.get("room"))
        stay = services.active_stay_in_room(room).first()
        items = [(get_object_or_404(Service, pk=i["service"], tenant=room.tenant), i["quantity"]) for i in d["items"]]
        return _do(services.create_request, ServiceRequestSerializer, tenant=room.tenant, branch=room.branch, room=room,
                   reservation=stay, kind=d["kind"], notes=d["notes"], items=items, user=request.user, request=request)

    @action(detail=True, methods=["post"], url_path="set-status")
    def set_status(self, request, pk=None):
        d = _data(request, StatusSerializer)
        return _do(services.advance_request, ServiceRequestSerializer, self.get_object(), d["status"], user=request.user, request=request)


class QRCodeViewSet(TenantScopedViewSet):
    base_queryset = QRCode.objects.select_related("room").order_by("label")
    serializer_class = QRCodeSerializer
    permission_classes = PERMS
    permission_map = {"*": ("rooms.manage",)}

    def perform_create(self, serializer):
        d = serializer.validated_data
        room = d.get("room")
        if d["kind"] == "room" and not room:
            raise ValidationError({"room": "Required for room QR codes."})
        serializer.save(tenant=self.request.user.tenant, branch=_branch_for(self.request.user, d.get("branch"), room))

    def perform_destroy(self, instance):
        instance.is_active = False  # printed codes stop working immediately
        instance.save(update_fields=["is_active", "updated_at"])

    @action(detail=True, methods=["get"])
    def printable(self, request, pk=None):
        qr = self.get_object()
        url = f"{settings.FRONTEND_URL.rstrip('/')}/q/{qr.token}"
        buf = BytesIO()
        width, height = A6
        c = canvas.Canvas(buf, pagesize=A6)
        c.setFont("Helvetica-Bold", 13)
        c.drawCentredString(width / 2, height - 40, qr.tenant.name[:35])
        c.setFont("Helvetica", 10)
        c.drawCentredString(width / 2, height - 58, qr.label[:45])
        widget = QrCodeWidget(url)
        x0, y0, x1, y1 = widget.getBounds()
        size = 200
        drawing = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
        drawing.add(widget)
        draw(drawing, c, (width - size) / 2, 90)
        c.drawCentredString(width / 2, 65, "Scan for guest services")
        c.showPage()
        c.save()
        resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="qr.pdf"'
        return resp


# ------------------------------------------------------------------ public guest portal (QR)
def _qr(token):
    return get_object_or_404(QRCode.objects.select_related("tenant", "branch", "room"), token=token, is_active=True,
                             tenant__status=Tenant.Status.ACTIVE)


class QRPortalView(APIView):
    """Hotel info and catalogue only. Never exposes who is staying or any booking details."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, token):
        qr = _qr(token)
        t = qr.tenant
        return Response({
            "hotel": {"name": t.name, "slug": t.slug, "primary_color": t.primary_color, "secondary_color": t.secondary_color,
                      "phone": qr.branch.phone or t.contact_phone, "whatsapp": t.whatsapp_number},
            "branch": qr.branch.name, "label": qr.label, "room_number": qr.room.number if qr.room else None,
            "currency": t.currency,
            "services": [{"id": str(s.id), "name": s.name, "category": s.category, "description": s.description,
                          "price": str(s.price)} for s in Service.objects.filter(tenant=t, is_active=True)],
        })


class QRRequestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "qr"

    def post(self, request, token):
        qr = _qr(token)
        d = _data(request, RequestInputSerializer)
        stay = None
        if d["booking_reference"] and qr.room:
            stay = services.active_stay_in_room(qr.room).filter(reference__iexact=d["booking_reference"].strip()).first()
        if d["items"] and stay is None:
            return Response({"error": {"code": "verification_required",
                                       "detail": "Enter the booking reference of the current stay in this room to order."}}, status=403)
        items = [(get_object_or_404(Service, pk=i["service"], tenant=qr.tenant), i["quantity"]) for i in d["items"]]
        try:
            obj = services.create_request(tenant=qr.tenant, branch=qr.branch, room=qr.room, reservation=stay, kind=d["kind"],
                                          notes=d["notes"], items=items, source="qr", request=request)
        except services.BookingError as e:
            return _err(e)
        return Response({"id": str(obj.id), "status": obj.status}, status=201)


class QRRequestStatusView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, token, pk):
        qr = _qr(token)
        obj = get_object_or_404(ServiceRequest, pk=pk, tenant=qr.tenant, room=qr.room, source="qr")
        return Response({"id": str(obj.id), "status": obj.status})
