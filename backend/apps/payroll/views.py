from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api import PERMS, call, valid
from apps.hr.models import Employee

from . import services
from .models import PayrollPeriod, Payslip, SalaryStructure

MONEY = {"max_digits": 12, "decimal_places": 2}
VIEW = ("payroll.view_all", "payroll.manage")
MANAGE = ("payroll.manage",)


def pdf_response(slip):
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 800

    def row(left, right="", bold=False):
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11)
        c.drawString(60, y, str(left)[:70])
        c.drawRightString(535, y, str(right))
        y -= 18
        if y < 60:
            c.showPage()
            y = 800

    p = slip.period
    row(slip.tenant.name, bold=True)
    row(f"Salary slip {p.year}-{p.month:02d}", bold=True)
    row(f"{slip.employee.user.full_name} ({slip.employee.employee_number})", slip.employee.job_title)
    y -= 10
    row("Basic salary", f"{slip.currency} {slip.basic}")
    for line in slip.lines:
        row(line["name"], f"{'-' if line['kind'] == 'deduction' else ''}{line['amount']}")
    y -= 10
    row("Net salary", f"{slip.currency} {slip.net}", bold=True)
    row("Paid on" if slip.paid_at else "Payment status",
        f"{slip.paid_at:%Y-%m-%d} ({slip.payment_method} {slip.payment_reference})" if slip.paid_at else "Not yet paid")
    c.save()
    response = HttpResponse(buf.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="payslip-{p.year}-{p.month:02d}.pdf"'
    response["Cache-Control"] = "no-store"
    return response


class ComponentInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    kind = serializers.ChoiceField(choices=["earning", "deduction"])
    calc = serializers.ChoiceField(choices=["fixed", "percent"])
    value = serializers.DecimalField(**MONEY, min_value=Decimal("0"))

    def validate(self, data):
        if data["calc"] == "percent" and data["value"] > 100:
            raise serializers.ValidationError("A percentage cannot exceed 100.")
        return data


class SalaryInput(serializers.Serializer):
    employee = serializers.UUIDField()
    effective_from = serializers.DateField()
    basic = serializers.DecimalField(**MONEY, min_value=Decimal("0"))
    components = ComponentInput(many=True, required=False, default=list, max_length=30)


class SalarySerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="employee.user.full_name", read_only=True)

    class Meta:
        model = SalaryStructure
        fields = ["id", "employee", "name", "effective_from", "basic", "components", "created_at"]


class PayslipSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="employee.user.full_name", read_only=True)
    year = serializers.IntegerField(source="period.year", read_only=True)
    month = serializers.IntegerField(source="period.month", read_only=True)

    class Meta:
        model = Payslip
        fields = ["id", "employee", "name", "year", "month", "currency", "basic", "earnings", "deductions", "net",
                  "lines", "paid_at", "payment_method", "payment_reference"]


class PeriodSerializer(serializers.ModelSerializer):
    payslips = PayslipSerializer(many=True, read_only=True)

    class Meta:
        model = PayrollPeriod
        fields = ["id", "year", "month", "status", "approved_at", "payslips"]


class PeriodInput(serializers.Serializer):
    year = serializers.IntegerField(min_value=2000, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)


class AdjustmentInput(serializers.Serializer):
    employee = serializers.UUIDField()
    name = serializers.CharField(max_length=100)
    kind = serializers.ChoiceField(choices=["earning", "deduction"])
    amount = serializers.DecimalField(**MONEY, min_value=Decimal("0.01"))


class DecisionInput(serializers.Serializer):
    approve = serializers.BooleanField()


class PayInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=["cash", "mobile_money", "bank_transfer"])
    reference = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")


class _HotelLevel:
    """Payroll is hotel-wide: branch-bound accounts and platform admins have no access."""
    permission_classes = PERMS

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.tenant_id is None or request.user.branch_id:
            raise PermissionDenied("Payroll is managed at hotel level.")

    def employee(self, pk):
        return get_object_or_404(Employee, pk=pk, tenant_id=self.request.user.tenant_id)


class SalaryViewSet(_HotelLevel, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = SalarySerializer
    permission_map = {"create": MANAGE, "*": VIEW}

    def get_queryset(self):
        qs = SalaryStructure.objects.filter(tenant_id=self.request.user.tenant_id).select_related("employee__user").order_by("employee", "-effective_from")
        employee = self.request.query_params.get("employee")
        return qs.filter(employee_id=serializers.UUIDField().to_internal_value(employee)) if employee else qs

    def create(self, request):
        d = valid(request, SalaryInput)
        return call(SalarySerializer, services.set_salary, status=201, employee=self.employee(d["employee"]),
                    effective_from=d["effective_from"], basic=d["basic"], components=[dict(c) for c in d["components"]],
                    actor=request.user, request=request)


class PeriodViewSet(_HotelLevel, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = PeriodSerializer
    permission_map = {"list": VIEW, "retrieve": VIEW, "*": MANAGE}

    def get_queryset(self):
        return PayrollPeriod.objects.filter(tenant_id=self.request.user.tenant_id) \
            .prefetch_related("payslips__employee__user").order_by("-year", "-month")

    def _fresh(self, fn, *args, status=200, **kwargs):
        """Run a service, then serialize a re-read period (payslips may have been rebuilt)."""
        return call(PeriodSerializer, lambda: self.get_queryset().get(pk=fn(*args, **kwargs).pk), status=status)

    def create(self, request):
        d = valid(request, PeriodInput)
        return self._fresh(services.create_period, status=201, tenant=request.user.tenant, actor=request.user, **d)

    @action(detail=True, methods=["post"])
    def regenerate(self, request, pk=None):
        return self._fresh(services.regenerate, self.get_object(), actor=request.user)

    @action(detail=True, methods=["post"])
    def adjustments(self, request, pk=None):
        d = valid(request, AdjustmentInput)
        return self._fresh(services.add_adjustment, self.get_object(), employee=self.employee(d["employee"]),
                           name=d["name"], kind=d["kind"], amount=d["amount"], actor=request.user, request=request)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        return self._fresh(services.submit, self.get_object(), actor=request.user, request=request)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        d = valid(request, DecisionInput)
        return self._fresh(services.decide, self.get_object(), d["approve"], actor=request.user, request=request)


class PayslipViewSet(_HotelLevel, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = PayslipSerializer
    permission_map = {"pay": MANAGE, "*": VIEW}

    def get_queryset(self):
        return Payslip.objects.filter(tenant_id=self.request.user.tenant_id) \
            .select_related("employee__user", "period", "tenant").order_by("-period__year", "-period__month")

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        d = valid(request, PayInput)
        return call(PayslipSerializer, services.pay, self.get_object(), actor=request.user, request=request, **d)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        return pdf_response(self.get_object())


def _own_slips(user):
    if user.is_customer or not user.has_role_permission("payroll.view_own"):
        raise PermissionDenied("Staff only.")
    return Payslip.objects.filter(employee__user=user, period__status__in=["approved", "paid"]) \
        .select_related("employee__user", "period", "tenant").order_by("-period__year", "-period__month")


class MySalaryView(APIView):
    def get(self, request):
        slips = _own_slips(request.user)
        employee = Employee.objects.filter(user=request.user).first()
        structure = services.current_structure(employee, timezone.localdate()) if employee else None
        return Response({"structure": SalarySerializer(structure).data if structure else None,
                         "payslips": PayslipSerializer(slips, many=True).data})


class MyPayslipPdfView(APIView):
    def get(self, request, pk):
        return pdf_response(get_object_or_404(_own_slips(request.user), pk=pk))
