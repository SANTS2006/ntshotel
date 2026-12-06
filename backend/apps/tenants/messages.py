"""Contact messages and feedback from the public websites, and the inboxes where staff read them."""
import logging
from html import escape

from django.conf import settings
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.core.api import PERMS, valid
from apps.core.permissions import IsPlatformAdmin, PasswordChangeNotPending
from apps.guestcare.services import notify
from apps.notifications.email import branded, platform_branded, send_email

from .models import Branch, SiteMessage, Tenant

log = logging.getLogger(__name__)
CATEGORIES = ["service", "rooms", "website", "staff", "other"]


class ContactInput(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    message = serializers.CharField(max_length=3000)
    consent = serializers.BooleanField()

    def validate_consent(self, value):
        if not value:
            raise serializers.ValidationError("Please agree, so that we may use your details to reply.")
        return value


class FeedbackInput(serializers.Serializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)
    category = serializers.ChoiceField(choices=CATEGORIES, required=False, default="other")
    message = serializers.CharField(max_length=3000, required=False, allow_blank=True, default="")
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, default="")


def _alert(msg):
    """Tell the people who should read it: in the app and by email. A failure here never loses the message."""
    try:
        feedback = msg.kind == SiteMessage.Kind.FEEDBACK
        tenant = msg.tenant
        where = tenant.name if tenant else settings.PLATFORM_NAME
        who = escape(msg.name or "Someone")
        contact = " ".join(f"({escape(x)})" for x in (msg.email, msg.phone) if x)
        rows = [f"<p><b>From:</b> {who} {contact}</p>"]
        if feedback:
            rows.append(f"<p><b>Rating:</b> {msg.rating} out of 5 &middot; {escape(msg.category or 'other')}</p>")
        if msg.message:
            rows.append('<p style="margin:12px 0;padding:12px 16px;background:#f3f5f8;border-radius:8px">'
                        f"{escape(msg.message).replace(chr(10), '<br>')}</p>")
        if msg.email:
            rows.append("<p>Reply to this email to answer them.</p>")
        title = "New feedback" if feedback else "New message"
        subject = f"{where}: {title.lower()}" + (f" from {msg.name}" if msg.name else "")
        reply = msg.email or None
        platform_to = {e for e in User.objects.filter(is_platform_admin=True, is_active=True).values_list("email", flat=True)}
        if tenant is None:
            platform_to.add(settings.PLATFORM_CONTACT_EMAIL)
            for to in filter(None, platform_to):
                send_email(to, subject, platform_branded(title, "".join(rows)), reply_to=reply)
            return
        main = Branch.objects.filter(tenant=tenant, is_main=True).first()
        if main:
            notify(tenant=tenant, branch=main, permission="settings.manage", kind=msg.kind, title=f"{title} on your website",
                   body=(msg.message or f"{msg.rating} out of 5")[:200])
        if tenant.contact_email:
            send_email(tenant.contact_email, subject, branded(tenant, title, "".join(rows)), sender_name=tenant.name, reply_to=reply)
        if feedback:  # the platform sees what guests say about every hotel
            about = f"<p>About <b>{escape(tenant.name)}</b>.</p>" + "".join(rows)
            for to in filter(None, platform_to):
                send_email(to, subject, platform_branded(title, about), reply_to=reply)
    except Exception:  # noqa: BLE001
        log.exception("Could not send the alert for a website message")


@extend_schema(request=ContactInput, responses={201: None})
class SubmitView(APIView):
    """Anyone may send one. Throttled; the hotel (if any) comes from the address, never from the body."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "message"
    kind = SiteMessage.Kind.CONTACT

    def post(self, request, slug=None):
        tenant = get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE) if slug else None
        contact = self.kind == SiteMessage.Kind.CONTACT
        d = dict(valid(request, ContactInput if contact else FeedbackInput))
        msg = SiteMessage.objects.create(tenant=tenant, kind=self.kind, consent=bool(d.pop("consent", False)), **d)
        _alert(msg)
        return Response({"detail": "Thank you. Your message has been received."}, status=201)


@extend_schema(request=FeedbackInput, responses={201: None})
class FeedbackSubmitView(SubmitView):
    kind = SiteMessage.Kind.FEEDBACK


class InboxSerializer(serializers.ModelSerializer):
    hotel = serializers.SerializerMethodField()

    def get_hotel(self, obj) -> str:
        return obj.tenant.name if obj.tenant_id else settings.PLATFORM_NAME

    class Meta:
        model = SiteMessage
        fields = ["id", "kind", "hotel", "name", "email", "phone", "rating", "category", "message", "status", "created_at"]
        read_only_fields = fields


@extend_schema_view(retrieve=extend_schema(parameters=[OpenApiParameter("id", str, OpenApiParameter.PATH)]), read=extend_schema(parameters=[OpenApiParameter("id", str, OpenApiParameter.PATH)], request=None))
class Inbox(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = InboxSerializer
    kind = SiteMessage.Kind.CONTACT

    @action(detail=True, methods=["post"], url_path="read")
    def read(self, request, pk=None):
        obj = self.get_object()
        obj.status = SiteMessage.Status.READ
        obj.save(update_fields=["status", "updated_at"])
        return Response(InboxSerializer(obj).data)


class HotelInbox(Inbox):
    """A hotel's own messages only: the hotel is the signed-in person's, never a request parameter."""

    permission_classes = PERMS
    permission_map = {"*": ("settings.manage",)}

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return SiteMessage.objects.none()
        return SiteMessage.objects.filter(tenant=self.request.user.tenant_id, kind=self.kind)


class HotelContact(HotelInbox):
    kind = SiteMessage.Kind.CONTACT


class HotelFeedback(HotelInbox):
    kind = SiteMessage.Kind.FEEDBACK


class PlatformInbox(Inbox):
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]


class PlatformContact(PlatformInbox):
    """Messages sent from the platform's own website."""

    kind = SiteMessage.Kind.CONTACT

    def get_queryset(self):
        return SiteMessage.objects.filter(tenant__isnull=True, kind=self.kind)


class PlatformFeedback(PlatformInbox):
    """Feedback from the platform's website and from every hotel's."""

    kind = SiteMessage.Kind.FEEDBACK

    def get_queryset(self):
        return SiteMessage.objects.filter(kind=self.kind).select_related("tenant")
