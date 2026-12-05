from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.avatars import avatar_url
from apps.accounts.models import Role, User
from apps.audit_logs.service import log_action
from apps.core.api import PERMS, call, error, valid
from apps.core.fields import TenantPrimaryKeyField
from apps.reservations.services import BookingError
from apps.tenants.models import Branch, Department

from . import rota, services
from .models import Attendance, Employee, LeaveRequest, PerformanceReview, PublicHoliday, RosterShift


def hotel_staff(user):
    """Staff accounts visible to a manager: own hotel, own branch if branch-bound, never customers."""
    if user.tenant_id is None:
        return User.objects.none()
    qs = User.objects.filter(tenant_id=user.tenant_id, is_customer=False, is_platform_admin=False)
    return qs.filter(branch_id=user.branch_id) if user.branch_id else qs


class StaffSerializer(serializers.ModelSerializer):
    role = serializers.CharField(source="role.code", read_only=True, default=None)  # the one they are acting in
    roles = serializers.SerializerMethodField()
    avatar = serializers.SerializerMethodField()

    def get_avatar(self, user) -> str | None:
        return avatar_url(user)

    def get_roles(self, user) -> list[str]:
        return [r.code for r in user.assigned_roles()]

    class Meta:
        model = User
        fields = ["id", "email", "full_name", "avatar", "phone", "role", "roles", "branch", "is_active", "must_change_password", "mfa_enabled", "date_joined"]


class StaffInput(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=200)
    phone = serializers.CharField(required=False, allow_blank=True, max_length=30, default="")
    role = serializers.SlugField()
    extra_roles = serializers.ListField(child=serializers.SlugField(), required=False, default=list, max_length=20)
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False, allow_null=True, default=None)


class StaffUpdate(serializers.Serializer):
    full_name = serializers.CharField(required=False, max_length=200)
    phone = serializers.CharField(required=False, allow_blank=True, max_length=30)
    role = serializers.SlugField(required=False)
    branch = TenantPrimaryKeyField(queryset=Branch.objects.all(), required=False, allow_null=True)


class StaffRolesInput(serializers.Serializer):
    roles = serializers.ListField(child=serializers.SlugField(), min_length=1, max_length=20)


class StaffViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = StaffSerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        return hotel_staff(self.request.user).select_related("role").prefetch_related("roles").order_by("full_name", "email")

    def _role(self, code):
        return get_object_or_404(Role, tenant_id=self.request.user.tenant_id, code=code)

    def create(self, request):
        if request.user.tenant_id is None:
            raise PermissionDenied("Use a hotel account.")
        d = valid(request, StaffInput)
        branch = d["branch"] or request.user.branch
        return call(StaffSerializer, services.create_staff, status=201, actor=request.user, email=d["email"],
                    full_name=d["full_name"], phone=d["phone"], role=self._role(d["role"]), branch=branch,
                    extra_roles=[self._role(c) for c in dict.fromkeys(d["extra_roles"]) if c != d["role"]], request=request)

    def partial_update(self, request, pk=None):
        d = dict(valid(request, StaffUpdate))
        if "role" in d:
            d["role"] = self._role(d["role"])
        if "branch" not in request.data:
            d.pop("branch", None)
        return call(StaffSerializer, services.update_staff, self.get_object(), actor=request.user, request=request, **d)

    @action(detail=True, methods=["post"], url_path="roles")
    def set_roles(self, request, pk=None):
        d = valid(request, StaffRolesInput)
        return call(StaffSerializer, services.set_roles, self.get_object(), actor=request.user, request=request,
                    roles=[self._role(c) for c in dict.fromkeys(d["roles"])])

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        return call(StaffSerializer, services.deactivate, self.get_object(), actor=request.user, request=request)

    @action(detail=True, methods=["post"])
    def reactivate(self, request, pk=None):
        return call(StaffSerializer, services.reactivate, self.get_object(), actor=request.user, request=request)

    @action(detail=True, methods=["post"], url_path="reset-two-step")
    def reset_two_step(self, request, pk=None):
        return call(StaffSerializer, services.reset_two_step, self.get_object(), actor=request.user, request=request)

    @action(detail=True, methods=["post"], url_path="resend-invitation")
    def resend_invitation(self, request, pk=None):
        return call(StaffSerializer, services.resend_invitation, self.get_object(), actor=request.user, request=request)


class EmployeeSerializer(serializers.ModelSerializer):
    user = serializers.UUIDField(source="user_id", read_only=True)
    name = serializers.CharField(source="user.full_name", read_only=True)
    department = TenantPrimaryKeyField(queryset=Department.objects.all(), required=False, allow_null=True)

    class Meta:
        model = Employee
        fields = ["id", "user", "name", "department", "employee_number", "job_title", "hire_date", "end_date", "rest_days"]
        read_only_fields = ["id"]
        validators = []

    def validate_rest_days(self, value):
        try:
            return rota.parse_rest_days(value)
        except ValueError as e:
            raise serializers.ValidationError(str(e)) from e


class EmployeeViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin,
                      viewsets.GenericViewSet):
    serializer_class = EmployeeSerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        return Employee.objects.filter(user__in=hotel_staff(self.request.user)).select_related("user").order_by("employee_number")

    def _check_number(self, number, exclude=None):
        qs = Employee.objects.filter(tenant_id=self.request.user.tenant_id, employee_number__iexact=number)
        if qs.exclude(pk=exclude).exists():
            raise serializers.ValidationError({"employee_number": "This number is already used."})

    def perform_create(self, serializer):
        user = get_object_or_404(hotel_staff(self.request.user), pk=serializers.UUIDField().to_internal_value(
            self.request.data.get("user") or ""))
        if Employee.objects.filter(user=user).exists():
            raise serializers.ValidationError({"user": "This person already has an employee record."})
        self._check_role(user)
        self._check_number(serializer.validated_data["employee_number"])
        serializer.save(tenant=self.request.user.tenant, user=user)

    @action(detail=True, methods=["get"], url_path="leave-balance")
    def leave_balance(self, request, pk=None):
        return Response(rota.leave_balance(self.get_object(), timezone.localdate().year))

    def _check_role(self, target):
        if not services.can_manage_person(self.request.user, target):
            raise PermissionDenied("You cannot manage this staff member.")

    def perform_update(self, serializer):
        self._check_role(serializer.instance.user)
        if "employee_number" in serializer.validated_data:
            self._check_number(serializer.validated_data["employee_number"], serializer.instance.pk)
        serializer.save()


class AttendanceSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="employee.user.full_name", read_only=True)

    class Meta:
        model = Attendance
        fields = ["id", "employee", "name", "clock_in", "clock_out"]


class LeaveSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="employee.user.full_name", read_only=True)

    class Meta:
        model = LeaveRequest
        fields = ["id", "employee", "name", "kind", "start_date", "end_date", "reason", "status", "decided_at"]


class LeaveInput(serializers.Serializer):
    kind = serializers.CharField(max_length=30)
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    reason = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class DecisionInput(serializers.Serializer):
    approve = serializers.BooleanField()


class AttendanceViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Managers' view of their staff's attendance."""
    serializer_class = AttendanceSerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        return Attendance.objects.filter(employee__user__in=hotel_staff(self.request.user)) \
            .select_related("employee__user").order_by("-clock_in")


class LeaveViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = LeaveSerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        return LeaveRequest.objects.filter(employee__user__in=hotel_staff(self.request.user)) \
            .select_related("employee__user").order_by("-created_at")

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        d = valid(request, DecisionInput)
        return call(LeaveSerializer, services.decide_leave, self.get_object(), d["approve"], actor=request.user, request=request)


class RosterSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="employee.user.full_name", read_only=True)
    hours = serializers.SerializerMethodField()
    on_leave = serializers.SerializerMethodField()
    start_time = serializers.TimeField(format="%H:%M")
    end_time = serializers.TimeField(format="%H:%M")

    class Meta:
        model = RosterShift
        fields = ["id", "employee", "name", "date", "start_time", "end_time", "hours", "on_leave", "note"]

    def get_hours(self, shift) -> float:
        return rota.hours(shift)

    def get_on_leave(self, shift) -> bool:
        """True when leave was approved after the shift was planned, so someone needs to cover it."""
        return any(x.status == "approved" and x.start_date <= shift.date <= x.end_date
                   for x in shift.employee.leave_requests.all())


class RosterInput(serializers.Serializer):
    employee = serializers.UUIDField()
    date = serializers.DateField()
    start_time = serializers.TimeField()
    end_time = serializers.TimeField()
    note = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")


class RosterRange(serializers.Serializer):
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)


def _shifts():
    return RosterShift.objects.select_related("employee__user").prefetch_related("employee__leave_requests") \
        .order_by("date", "start_time", "employee__employee_number")


class RosterViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = RosterSerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        qs = _shifts().filter(employee__user__in=hotel_staff(self.request.user))
        if self.action != "list":
            return qs
        s = RosterRange(data=self.request.query_params)
        s.is_valid(raise_exception=True)
        start = s.validated_data.get("start", timezone.localdate() - timedelta(days=1))
        qs = qs.filter(date__gte=start)
        return qs.filter(date__lte=s.validated_data["end"]) if "end" in s.validated_data else qs

    def create(self, request):
        d = valid(request, RosterInput)
        employee = get_object_or_404(Employee, pk=d["employee"], user__in=hotel_staff(request.user))
        return call(RosterSerializer, rota.add_shift, employee=employee, day=d["date"], start=d["start_time"],
                    end=d["end_time"], note=d["note"], actor=request.user, request=request, status=201)

    def destroy(self, request, pk=None):
        try:
            rota.remove_shift(self.get_object(), actor=request.user, today=timezone.localdate(), request=request)
        except BookingError as e:
            return error(e)
        return Response(status=204)


class _Self(APIView):
    """Staff acting on their own record only."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.is_customer or request.user.tenant_id is None:
            raise PermissionDenied("Staff only.")


class ClockView(_Self):
    def post(self, request, direction):
        fn = services.clock_in if direction == "in" else services.clock_out
        return call(AttendanceSerializer, fn, request.user)


class MyLeaveView(_Self):
    def get(self, request):
        qs = LeaveRequest.objects.filter(employee__user=request.user).order_by("-created_at")
        return Response(LeaveSerializer(qs, many=True).data)

    def post(self, request):
        return call(LeaveSerializer, services.request_leave, request.user, status=201, **valid(request, LeaveInput))


class MyLeaveCancelView(_Self):
    def post(self, request, pk):
        leave = get_object_or_404(LeaveRequest, pk=pk, employee__user=request.user)
        try:
            return Response(LeaveSerializer(services.cancel_leave(leave, user=request.user)).data)
        except BookingError as e:
            return error(e)


class MyRosterView(_Self):
    def get(self, request):
        qs = _shifts().filter(employee__user=request.user, date__gte=timezone.localdate() - timedelta(days=1))[:60]
        return Response(RosterSerializer(qs, many=True).data)


class MyLeaveBalanceView(_Self):
    def get(self, request):
        employee = Employee.objects.filter(user=request.user).select_related("tenant").first()
        return Response(rota.leave_balance(employee, timezone.localdate().year) if employee else [])


class HolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = PublicHoliday
        fields = ["id", "date", "name"]
        read_only_fields = ["id"]
        validators = []


class HolidayViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """Hotel-wide, so only hotel-level managers may change them."""
    serializer_class = HolidaySerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        return PublicHoliday.objects.filter(tenant_id=self.request.user.tenant_id).order_by("-date")

    def _hotel_level(self):
        if self.request.user.tenant_id is None or self.request.user.branch_id:
            raise PermissionDenied("Public holidays are managed at hotel level.")

    def perform_create(self, serializer):
        self._hotel_level()
        if self.get_queryset().filter(date=serializer.validated_data["date"]).exists():
            raise serializers.ValidationError({"date": "This day is already a holiday."})
        holiday = serializer.save(tenant=self.request.user.tenant)
        log_action("hr.holiday_added", request=self.request, resource=holiday, new={"date": str(holiday.date)})

    def perform_destroy(self, instance):
        self._hotel_level()
        log_action("hr.holiday_removed", request=self.request, resource=instance, previous={"date": str(instance.date)})
        instance.delete()


class AppraisalSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="employee.user.full_name", read_only=True)
    reviewer_name = serializers.CharField(source="reviewer.full_name", read_only=True, default="")
    overall = serializers.FloatField(read_only=True)

    class Meta:
        model = PerformanceReview
        fields = ["id", "employee", "name", "period_start", "period_end", *PerformanceReview.CRITERIA, "overall",
                  "comments", "goals", "reviewer_name", "acknowledged_at", "employee_comment", "created_at"]


def _rating():
    return serializers.IntegerField(min_value=1, max_value=5)


class AppraisalInput(serializers.Serializer):
    employee = serializers.UUIDField()
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    quality = _rating()
    punctuality = _rating()
    teamwork = _rating()
    guest_service = _rating()
    comments = serializers.CharField(required=False, allow_blank=True, max_length=2000, default="")
    goals = serializers.CharField(required=False, allow_blank=True, max_length=2000, default="")


class AcknowledgeInput(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")


def _reviews():
    return PerformanceReview.objects.select_related("employee__user", "reviewer").order_by("-period_end", "-created_at")


class ReviewViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = AppraisalSerializer
    permission_classes = PERMS
    permission_map = {"*": ("staff.manage",)}

    def get_queryset(self):
        # a manager's own reviews are read through "my work", not edited here
        return _reviews().filter(employee__user__in=hotel_staff(self.request.user))

    def create(self, request):
        d = valid(request, AppraisalInput)
        employee = get_object_or_404(Employee.objects.select_related("user__role", "tenant"), pk=d["employee"],
                                     user__in=hotel_staff(request.user))
        return call(AppraisalSerializer, services.add_review, status=201, employee=employee, actor=request.user,
                    period_start=d["period_start"], period_end=d["period_end"],
                    ratings={c: d[c] for c in PerformanceReview.CRITERIA}, comments=d["comments"], goals=d["goals"],
                    request=request)

    def destroy(self, request, pk=None):
        try:
            services.remove_review(self.get_object(), actor=request.user, request=request)
        except BookingError as e:
            return error(e)
        return Response(status=204)


class MyReviewsView(_Self):
    def get(self, request):
        return Response(AppraisalSerializer(_reviews().filter(employee__user=request.user)[:20], many=True).data)


class MyReviewAcknowledgeView(_Self):
    def post(self, request, pk):
        review = get_object_or_404(PerformanceReview, pk=pk, employee__user=request.user)
        d = valid(request, AcknowledgeInput)
        return call(AppraisalSerializer, services.acknowledge_review, review, user=request.user, comment=d["comment"],
                    request=request)
