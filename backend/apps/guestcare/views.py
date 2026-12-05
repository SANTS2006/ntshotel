from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.audit_logs.service import log_action
from apps.core.api import PERMS, branch_for, error, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.scoping import scope_queryset
from apps.reservations.models import Reservation
from apps.reservations.services import BookingError
from apps.tenants.models import Branch

from apps.notifications.models import Delivery

from .models import Complaint, LostItem, Notification
from .realtime import TICKET_SECONDS, issue_ticket
from .services import notify, notify_user

STAFF = ("checkin.manage", "rooms.view", "housekeeping.work", "housekeeping.manage")
DESK = ("checkin.manage", "housekeeping.manage")


class LostItemSerializer(serializers.ModelSerializer):
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False)

    class Meta:
        model = LostItem
        fields = ["id", "branch", "description", "location_found", "image", "status", "claimant_name", "claimant_contact",
                  "closed_at", "created_at"]
        read_only_fields = ["id", "status", "claimant_name", "claimant_contact", "closed_at"]


class LostUpdate(serializers.Serializer):
    status = serializers.ChoiceField(choices=["claimed", "returned", "disposed"])
    claimant_name = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")
    claimant_contact = serializers.CharField(required=False, allow_blank=True, max_length=150, default="")


class ComplaintSerializer(serializers.ModelSerializer):
    class Meta:
        model = Complaint
        fields = ["id", "reservation", "category", "description", "status", "assigned_to", "response", "resolved_at", "created_at"]


class ComplaintInput(serializers.Serializer):
    category = serializers.CharField(max_length=60)
    description = serializers.CharField(max_length=3000)
    reservation = serializers.UUIDField(required=False)
    branch = serializers.UUIDField(required=False)


class ComplaintUpdate(serializers.Serializer):
    assigned_to = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False)
    response = serializers.CharField(required=False, max_length=3000)
    resolve = serializers.BooleanField(default=False)


class LostItemViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = LostItemSerializer
    permission_classes = PERMS
    permission_map = {"update_item": DESK, "*": STAFF}

    def get_queryset(self):
        return scope_queryset(LostItem.objects.order_by("-created_at"), self.request.user)

    def create(self, request):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save(tenant=request.user.tenant, branch=branch_for(request.user, s.validated_data.get("branch")), found_by=request.user)
        return Response(s.data, status=201)

    @action(detail=True, methods=["post"], url_path="update")
    def update_item(self, request, pk=None):
        item = self.get_object()
        d = valid(request, LostUpdate)
        if item.status in ("returned", "disposed"):
            return error(BookingError("This item is already closed."))
        if d["status"] in ("claimed", "returned") and not (d["claimant_name"] or item.claimant_name):
            return error(BookingError("Record who is claiming the item."))
        item.status = d["status"]
        item.claimant_name = d["claimant_name"] or item.claimant_name
        item.claimant_contact = d["claimant_contact"] or item.claimant_contact
        if d["status"] in ("returned", "disposed"):
            item.closed_at = timezone.now()
        item.save()
        log_action(f"lost_item.{item.status}", request=request, branch=item.branch, resource=item)
        return Response(LostItemSerializer(item).data)


class ComplaintViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = ComplaintSerializer
    permission_classes = PERMS
    permission_map = {"*": ("checkin.manage",)}

    def get_queryset(self):
        return scope_queryset(Complaint.objects.order_by("-created_at"), self.request.user)

    def create(self, request):
        d = valid(request, ComplaintInput)
        res = None
        if d.get("reservation"):
            res = get_object_or_404(scope_queryset(Reservation.objects.all(), request.user), pk=d["reservation"])
        data_branch = get_object_or_404(scope_queryset(Branch.objects.all(), request.user), pk=d["branch"]) if d.get("branch") else None
        branch = branch_for(request.user, data_branch, res.branch if res else None)
        obj = Complaint.objects.create(tenant=request.user.tenant, branch=branch, reservation=res, submitted_by=request.user,
                                       category=d["category"], description=d["description"])
        return Response(ComplaintSerializer(obj).data, status=201)

    @action(detail=True, methods=["post"], url_path="update")
    def update_complaint(self, request, pk=None):
        obj = self.get_object()
        d = valid(request, ComplaintUpdate)
        if obj.status == "resolved":
            return error(BookingError("This complaint is already resolved."))
        who = d.get("assigned_to")
        if who:
            if who.tenant_id != obj.tenant_id or who.is_customer or (who.branch_id and who.branch_id != obj.branch_id):
                return error(BookingError("That person cannot be assigned."))
            obj.assigned_to, obj.status = who, "in_progress"
            if who.pk != request.user.pk:
                notify_user(who, "complaint_assigned", "A complaint was assigned to you", obj.category)
        obj.response = d.get("response", obj.response)
        if d["resolve"]:
            if not obj.response:
                return error(BookingError("Record a response before resolving."))
            obj.status, obj.resolved_at = "resolved", timezone.now()
        obj.save()
        log_action("complaint.updated", request=request, branch=obj.branch, resource=obj, new={"status": obj.status})
        return Response(ComplaintSerializer(obj).data)


class MyComplaintsView(APIView):
    """Customers raise and follow complaints about their own stays only."""

    def get(self, request):
        if not request.user.is_customer:
            return Response(status=403)
        qs = Complaint.objects.filter(tenant=request.user.tenant, submitted_by=request.user).order_by("-created_at")
        return Response(ComplaintSerializer(qs, many=True).data)

    def post(self, request):
        if not (request.user.is_customer and request.user.email_verified):
            return Response(status=403)
        d = valid(request, ComplaintInput)
        res = get_object_or_404(Reservation, pk=d.get("reservation"), tenant=request.user.tenant, guest__user=request.user)
        obj = Complaint.objects.create(tenant=res.tenant, branch=res.branch, reservation=res, submitted_by=request.user,
                                       category=d["category"], description=d["description"])
        notify(tenant=res.tenant, branch=res.branch, permission="checkin.manage", kind="complaint",
               title="New guest complaint", body=obj.category)
        return Response(ComplaintSerializer(obj).data, status=201)


class DeliverySerializer(serializers.ModelSerializer):
    class Meta:
        model = Delivery
        fields = ["channel", "status", "detail"]


class NotificationSerializer(serializers.ModelSerializer):
    deliveries = DeliverySerializer(many=True, read_only=True)

    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "read_at", "created_at", "deliveries"]


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Each user sees only their own notifications."""
    serializer_class = NotificationSerializer

    def get_queryset(self):
        return (Notification.objects.filter(user=self.request.user).prefetch_related("deliveries")
                .order_by("-created_at"))

    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        return Response({"unread": self.get_queryset().filter(read_at__isnull=True).count()})

    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        updated = self.get_queryset().filter(read_at__isnull=True).update(read_at=timezone.now())
        return Response({"updated": updated})

    @action(detail=False, methods=["post"], url_path="ws-ticket")
    def ws_ticket(self, request):
        return Response({"ticket": issue_ticket(request.user), "expires_in": TICKET_SECONDS, "path": "/ws/notifications/"})

    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        n = self.get_object()
        n.read_at = n.read_at or timezone.now()
        n.save(update_fields=["read_at", "updated_at"])
        return Response(NotificationSerializer(n).data)
