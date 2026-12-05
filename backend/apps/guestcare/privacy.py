"""A guest's right to see their data and have it removed, and how long a hotel keeps it.

Removal strips who the person is; it does not delete bookings or money records. Invoices already issued, receipts,
payments, refunds and the audit log stay as they were, and existing backups still contain the old details until they
expire.
"""
import calendar
from datetime import timedelta
from html import escape

from django.db import transaction
from django.db.models import Max, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import EmailVerificationCode, InvitationToken, PasswordResetToken, User
from apps.accounts.security import revoke_sessions
from apps.audit_logs.service import log_action
from apps.core.api import error, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.core.permissions import PasswordChangeNotPending
from apps.core.scoping import scope_queryset
from apps.events.models import EventBooking, EventInquiry
from apps.marketing.models import Review
from apps.notifications.email import branded, send_email
from apps.operations.models import ServiceRequest
from apps.payments import services as payments
from apps.payments.models import BookingRefund, Invoice, Payment
from apps.reservations.models import GroupBooking, Guest, Reservation
from apps.reservations.services import BookingError, expire_stale_holds
from apps.tenants.models import Tenant

from .models import Complaint, ErasureRequest, LostItem, Notification
from .services import notify

REMOVED = "Removed guest"
GONE_TEXT = "[removed]"
LIVE = ("pending", "awaiting_payment", "confirmed", "partially_paid", "checked_in")
MIN_RETENTION_MONTHS = 6


# ---------------------------------------------------------------- who is "this person"
def profiles(guest):
    """A signed-up customer has a profile per branch visited; a walk-in is just the one record."""
    if guest.user_id:
        return list(Guest.objects.filter(tenant_id=guest.tenant_id, user_id=guest.user_id))
    return [guest]


def _account(people):
    """The customer account to remove with the profiles. Staff accounts are never touched."""
    user = next((p.user for p in people if p.user_id), None)
    return user if user and user.is_customer and not user.role_id and not user.is_platform_admin else None


# ---------------------------------------------------------------- access
def export(tenant, people, user=None):
    """Everything held about the person, as plain data."""
    ids = [p.pk for p in people]
    user = user or next((p.user for p in people if p.user_id), None)
    reservations = list(Reservation.objects.filter(tenant=tenant, guest_id__in=ids).prefetch_related(
        "allocations__room", "allocations__bed").order_by("check_in"))
    res_ids = [r.pk for r in reservations]
    emails = {e.lower() for e in [*(p.email for p in people), user.email if user else ""] if e}
    by_email = Q(pk__in=[])
    for email in emails:
        by_email |= Q(email__iexact=email)

    def values(qs, *fields):
        return list(qs.values(*fields))

    return {
        "hotel": tenant.name,
        "produced_at": timezone.now(),
        "account": None if not user else {
            "email": user.email, "name": user.full_name, "phone": user.phone, "joined": user.date_joined,
            "google_linked": bool(user.google_sub), "two_step": user.mfa_enabled,
            "terms_accepted_at": user.terms_accepted_at, "notification_choices": user.notification_prefs},
        "guest_records": values(Guest.objects.filter(pk__in=ids), "full_name", "email", "phone", "nationality",
                                "id_type", "id_number", "address", "emergency_contact", "preferences", "notes",
                                "is_vip", "created_at"),
        "bookings": [{
            "reference": r.reference, "status": r.status, "check_in": r.check_in, "check_out": r.check_out,
            "adults": r.adults, "children": r.children, "currency": r.currency, "total": r.total,
            "paid": r.amount_paid, "special_requests": r.special_requests,
            "rooms": sorted({a.room.number for a in r.allocations.all()})} for r in reservations],
        "payments": values(Payment.objects.filter(reservation_id__in=res_ids), "reference", "reservation__reference",
                           "amount", "currency", "method", "status", "created_at", "receipt__number"),
        "refunds": values(BookingRefund.objects.filter(reservation_id__in=res_ids), "number",
                          "reservation__reference", "amount", "currency", "method", "created_at"),
        "invoices": values(Invoice.objects.filter(reservation_id__in=res_ids), "number", "kind", "total",
                           "currency", "created_at"),
        "reviews": values(Review.objects.filter(reservation_id__in=res_ids), "reservation__reference", "overall",
                          "text", "response", "created_at"),
        "complaints": values(Complaint.objects.filter(
            Q(reservation_id__in=res_ids) | Q(submitted_by=user, tenant=tenant) if user else
            Q(reservation_id__in=res_ids)), "category", "description", "response", "status", "created_at"),
        "service_requests": values(ServiceRequest.objects.filter(reservation_id__in=res_ids), "kind", "status",
                                   "notes", "total", "created_at"),
        "event_inquiries": values(EventInquiry.objects.filter(by_email, tenant=tenant), "name", "email", "phone",
                                  "created_at"),
        "notifications": values(Notification.objects.filter(user=user, tenant=tenant), "title", "body",
                                "created_at") if user and user.is_customer else [],
    }


def export_response(data):
    resp = JsonResponse(data, json_dumps_params={"indent": 2})
    resp["Content-Disposition"] = 'attachment; filename="my-data.json"'
    resp["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- removal
def blockers(people):
    """Why these details cannot be removed yet."""
    expire_stale_holds()
    ids = [p.pk for p in people]
    reasons = []
    reservations = list(Reservation.objects.filter(guest_id__in=ids))
    if any(r.status in LIVE for r in reservations):
        reasons.append("There is a current or upcoming booking.")
    if any(payments.owed(r) > 0 for r in reservations if r.status not in LIVE):
        reasons.append("There is money still owed to the hotel.")
    if any(payments.refundable_amount(r) > 0 for r in reservations if r.status not in LIVE):
        reasons.append("There is money still to be given back to the guest.")
    if GroupBooking.objects.filter(organiser_id__in=ids, reservations__status__in=LIVE).exists():
        reasons.append("They organise a group booking that is not finished.")
    return reasons


@transaction.atomic
def anonymise(guest, *, user=None, request=None, why="requested"):
    guest = Guest.objects.select_for_update().get(pk=guest.pk)
    people = profiles(guest)
    reasons = blockers(people)
    if reasons:
        raise BookingError(" ".join(reasons))
    tenant, now = guest.tenant, timezone.now()
    ids = [p.pk for p in people]
    account = _account(people)
    emails = {e.lower() for e in [*(p.email for p in people), account.email if account else ""] if e}
    phones = {x for x in [*(p.phone for p in people), account.phone if account else ""] if x}
    reservations = Reservation.objects.filter(guest_id__in=ids)
    res_ids = list(reservations.values_list("pk", flat=True))

    reservations.update(special_requests="")
    Review.objects.filter(reservation_id__in=res_ids).update(text="", response="", author=None)
    complaints = Q(reservation_id__in=res_ids)
    if account:
        complaints |= Q(submitted_by=account)
    Complaint.objects.filter(complaints, tenant=tenant).update(description=GONE_TEXT, response="", submitted_by=None)
    ServiceRequest.objects.filter(reservation_id__in=res_ids).update(notes="")
    for group in GroupBooking.objects.filter(organiser_id__in=ids):
        group.name, group.notes = f"Group {group.reference}", ""
        group.save(update_fields=["name", "notes", "updated_at"])
    for email in emails:
        EventInquiry.objects.filter(tenant=tenant, email__iexact=email).update(
            name=REMOVED, email="removed@invalid.invalid", phone="")
        EventBooking.objects.filter(tenant=tenant, client_email__iexact=email, status__in=["completed", "cancelled"]) \
            .update(client_name=REMOVED, client_email="", client_phone="")
    contacts = [*emails, *phones]
    if contacts:
        LostItem.objects.filter(tenant=tenant, claimant_contact__in=contacts).update(
            claimant_name=REMOVED, claimant_contact="")

    Guest.objects.filter(pk__in=ids).update(
        full_name=REMOVED, email="", phone="", nationality="", id_type="", id_number="", address="",
        emergency_contact="", preferences="", notes="", is_vip=False, user=None, anonymised_at=now, updated_at=now)

    if account:
        revoke_sessions(account)
        Notification.objects.filter(user=account).delete()
        for model in (InvitationToken, PasswordResetToken, EmailVerificationCode):
            model.objects.filter(user=account).delete()
        if account.avatar:
            account.avatar.delete(save=False)
        account.email = f"removed-{account.pk.hex}@invalid.invalid"
        account.username = User.objects.make_username(account.email, account.tenant)
        account.full_name, account.phone, account.verified_phone, account.google_sub = REMOVED, "", "", ""
        account.notification_prefs, account.mfa_recovery, account.avatar = {}, [], ""
        account.mfa_enabled, account.mfa_secret, account.is_active = False, "", False
        account.set_unusable_password()
        account.save()

    log_action("guest.anonymised", request=request, user=user, tenant=tenant, branch=guest.branch, resource=guest,
               new={"profiles": len(ids), "account": bool(account), "why": why})
    return len(ids)


def open_request(guest, *, user=None, request=None, reason=""):
    with transaction.atomic():
        guest = Guest.objects.select_for_update().get(pk=guest.pk)
        if guest.anonymised_at:
            raise BookingError("These details have already been removed.")
        ids = [p.pk for p in profiles(guest)]
        existing = ErasureRequest.objects.filter(guest_id__in=ids, status=ErasureRequest.Status.PENDING).first()
        if existing:
            return existing, False
        made = ErasureRequest.objects.create(tenant=guest.tenant, branch=guest.branch, guest=guest,
                                             requested_by=user, reason=reason)
        notify(tenant=guest.tenant, branch=guest.branch, permission="settings.manage", exclude=user,
               kind="erasure_request", title="A guest asked for their data to be removed",
               body="Open Guest privacy to decide.")
        log_action("guest.erasure_requested", request=request, user=user, tenant=guest.tenant, branch=guest.branch,
                   resource=made)
    return made, True


@transaction.atomic
def decide(erasure, approve, *, user, request=None, note=""):
    erasure = ErasureRequest.objects.select_for_update().select_related("guest", "tenant").get(pk=erasure.pk)
    if erasure.status != ErasureRequest.Status.PENDING:
        raise BookingError("This request has already been decided.")
    if not approve and not note.strip():
        raise BookingError("Say why the request is refused.")
    tenant, address = erasure.tenant, erasure.guest.email or getattr(erasure.guest.user, "email", "")
    if approve:
        anonymise(erasure.guest, user=user, request=request)
        words = "Your personal details have been removed. Records of bookings and payments are kept, without them."
    else:
        words = f"Your request to remove your details was not carried out: {note.strip()}"
    erasure.status = ErasureRequest.Status.COMPLETED if approve else ErasureRequest.Status.REFUSED
    erasure.decided_by, erasure.decided_at, erasure.decision_note = user, timezone.now(), note.strip()
    erasure.save()
    log_action(f"guest.erasure_{erasure.status}", request=request, user=user, tenant=tenant, branch=erasure.branch,
               resource=erasure)
    if address:
        transaction.on_commit(lambda: send_email(
            address, f"{tenant.name}: your data request", branded(tenant, "Your data request", f"<p>{escape(words)}</p>"),
            sender_name=tenant.name), robust=True)
    return erasure


# ---------------------------------------------------------------- retention
def months_before(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return day.replace(year=year, month=month + 1, day=min(day.day, calendar.monthrange(year, month + 1)[1]))


def expired_guests(tenant, months=None):
    """Guests with nothing newer than the hotel's retention period. 0 months keeps everything."""
    months = int(tenant.settings.get("guest_data_retention_months", 0) if months is None else months)
    if months < MIN_RETENTION_MONTHS:
        return []
    cutoff = months_before(timezone.localdate(), months)
    old = Guest.objects.filter(tenant=tenant, anonymised_at__isnull=True, created_at__date__lt=cutoff).annotate(
        last=Max("reservations__check_out")).filter(Q(last__isnull=True) | Q(last__lt=cutoff)).select_related("user")
    found, seen = [], set()
    for guest in old.order_by("created_at"):
        if guest.pk in seen:
            continue
        people = profiles(guest)
        seen.update(p.pk for p in people)
        recent = any(p.created_at.date() >= cutoff or p.reservations.filter(check_out__gte=cutoff).exists()
                     for p in people)
        account = guest.user
        if account and account.last_login and account.last_login.date() >= cutoff:
            recent = True
        if not recent and not blockers(people):
            found.append(guest)
    return found


def apply_retention():
    removed = 0
    for tenant in Tenant.objects.filter(status=Tenant.Status.ACTIVE):
        for guest in expired_guests(tenant):
            try:
                removed += anonymise(guest, why="retention")
            except BookingError:
                continue  # something changed since it was chosen
    return removed


# ---------------------------------------------------------------- API
class HotelPrivacy(BasePermission):
    """Hotel-wide managers only: a person's records span branches."""
    def has_permission(self, request, view):
        u = request.user
        return bool(u.tenant_id and not u.branch_id and u.has_role_permission("settings.manage"))


STAFF = [IsAuthenticated, PasswordChangeNotPending, HotelPrivacy]


class IsCustomer(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user.tenant_id and request.user.is_customer)


CUSTOMER = [IsAuthenticated, PasswordChangeNotPending, IsCustomer]


class ErasureSerializer(serializers.ModelSerializer):
    guest_name = serializers.CharField(source="guest.full_name", read_only=True)
    blockers = serializers.SerializerMethodField()

    class Meta:
        model = ErasureRequest
        fields = ["id", "guest", "guest_name", "reason", "status", "decision_note", "decided_at", "created_at",
                  "blockers"]
        read_only_fields = fields

    def get_blockers(self, obj) -> list[str]:
        return blockers(profiles(obj.guest)) if obj.status == ErasureRequest.Status.PENDING else []


class ErasureInput(serializers.Serializer):
    guest = TenantPrimaryKeyField(queryset=Guest.objects.filter(anonymised_at__isnull=True))
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class MyErasureInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class DecisionInput(serializers.Serializer):
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


class MyErasureStatus(serializers.Serializer):
    status = serializers.CharField(allow_null=True)
    decision_note = serializers.CharField(allow_blank=True)


class ErasureViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = ErasureSerializer
    permission_classes = STAFF

    def get_queryset(self):
        qs = ErasureRequest.objects.select_related("guest", "guest__user").order_by("-created_at")
        return scope_queryset(qs, self.request.user)

    def create(self, request):
        d = valid(request, ErasureInput)
        try:
            made, new = open_request(d["guest"], user=request.user, request=request, reason=d.get("reason", ""))
        except BookingError as e:
            return error(e)
        return Response(ErasureSerializer(made).data, status=201 if new else 200)

    def _decide(self, approve):
        d = valid(self.request, DecisionInput)
        try:
            done = decide(self.get_object(), approve, user=self.request.user, request=self.request,
                          note=d.get("note", ""))
        except BookingError as e:
            return error(e)
        done.guest.refresh_from_db()
        return Response(ErasureSerializer(done).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self._decide(True)

    @action(detail=True, methods=["post"])
    def refuse(self, request, pk=None):
        return self._decide(False)


class GuestDataView(APIView):
    permission_classes = STAFF

    def get(self, request, pk):
        guest = get_object_or_404(scope_queryset(Guest.objects.all(), request.user), pk=pk, anonymised_at__isnull=True)
        log_action("guest.data_exported", request=request, tenant=guest.tenant, branch=guest.branch, resource=guest)
        return export_response(export(guest.tenant, profiles(guest)))


class RetentionPreviewView(APIView):
    """How many guests a retention period would remove if applied today."""
    permission_classes = STAFF

    def get(self, request):
        try:
            months = int(request.query_params.get("months", ""))
        except ValueError:
            months = None
        tenant = request.user.tenant
        current = int(tenant.settings.get("guest_data_retention_months", 0))
        return Response({"months": current if months is None else months,
                         "guests": len(expired_guests(tenant, months))})


class MyDataView(APIView):
    permission_classes = CUSTOMER

    def get(self, request):
        user = request.user
        people = list(Guest.objects.filter(tenant_id=user.tenant_id, user=user))
        log_action("customer.data_exported", request=request, tenant=user.tenant, resource=user)
        return export_response(export(user.tenant, people, user=user))


class MyErasureView(APIView):
    permission_classes = CUSTOMER

    def _state(self, status=200):
        latest = ErasureRequest.objects.filter(guest__user=self.request.user).order_by("-created_at").first()
        return Response({"status": latest.status if latest else None,
                         "decision_note": latest.decision_note if latest else ""}, status=status)

    def get(self, request):
        return self._state()

    def post(self, request):
        d = valid(request, MyErasureInput)
        user = request.user
        guest = Guest.objects.filter(tenant_id=user.tenant_id, user=user).order_by("created_at").first()
        if guest is None:  # signed up but never booked: there is still an account to remove
            branch = user.tenant.branches.order_by("-is_main", "created_at").first()
            guest = Guest.objects.create(tenant=user.tenant, branch=branch, user=user,
                                         full_name=user.full_name or user.email, email=user.email, phone=user.phone)
        try:
            _, new = open_request(guest, user=user, request=request, reason=d.get("reason", ""))
        except BookingError as e:
            return error(e)
        return self._state(201 if new else 200)
