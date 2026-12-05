from datetime import timedelta
from decimal import Decimal

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.permissions import PasswordChangeNotPending
from apps.core.scoping import scope_queryset
from apps.tenants.models import Branch

from . import dashboard
from .builders import REPORTS, Ctx
from .export import FORMATS


class Query(serializers.Serializer):
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)
    group = serializers.ChoiceField(choices=["day", "week", "month", "year"], default="day")
    branch = serializers.UUIDField(required=False)
    export = serializers.ChoiceField(choices=["json", "csv", "xlsx", "pdf"], default="json")


def _staff(request):
    user = request.user
    if user.is_customer or user.tenant_id is None:
        raise PermissionDenied("Use a hotel staff account.")
    return user


def _allowed(user, permissions):
    return any(user.has_role_permission(p) for p in permissions)


def _plain(value):
    return str(value) if isinstance(value, Decimal) else value


class DashboardView(APIView):
    permission_classes = [IsAuthenticated, PasswordChangeNotPending]

    def get(self, request):
        user = request.user
        if user.is_platform_admin:
            return Response(dashboard.platform_dashboard())
        if user.tenant_id is None:
            raise PermissionDenied("No hotel account.")
        return Response(dashboard.customer_dashboard(user) if user.is_customer else dashboard.staff_dashboard(user))


class ReportListView(APIView):
    def get(self, request):
        user = _staff(request)
        return Response([{"report": k, "title": v[1]} for k, v in REPORTS.items() if _allowed(user, v[2])])


class ReportView(APIView):
    def get(self, request, name):
        user = _staff(request)
        if name not in REPORTS:
            raise Http404
        builder, title, permissions = REPORTS[name]
        if not _allowed(user, permissions):
            raise PermissionDenied("Your role cannot view this report.")
        q = Query(data=request.query_params)
        q.is_valid(raise_exception=True)
        d = q.validated_data
        today = timezone.localdate()
        end = d.get("end", today)
        start = d.get("start", end - timedelta(days=29))
        if start > end or (end - start).days > (366 if name == "occupancy" else 366 * 5):
            raise serializers.ValidationError({"start": "Invalid or too long date range."})

        branch_id = user.branch_id
        # "view_branch" alone never grants hotel-wide figures.
        branch_only = user.has_role_permission("reports.view_branch") and not user.has_role_permission("reports.view_all")
        if branch_only and not branch_id and permissions[:2] == ("reports.view_all", "reports.view_branch"):
            raise PermissionDenied("Your account needs to be assigned to a branch.")
        if d.get("branch"):
            if branch_id and d["branch"] != branch_id:
                raise PermissionDenied("Not your branch.")
            branch_id = get_object_or_404(scope_queryset(Branch.objects.all(), user), pk=d["branch"]).pk
        if name == "payroll" and (user.branch_id or d.get("branch")):
            raise PermissionDenied("Payroll is reported for the whole hotel.")

        ctx = Ctx(tenant=user.tenant, branch_id=branch_id, start=start, end=end, group=d["group"],
                  payroll_visible=user.has_role_permission("payroll.view_all"))
        columns, rows, summary = builder(ctx)
        report = {"report": name, "title": title, "hotel": user.tenant.name, "from": str(start), "to": str(end),
                  "columns": columns, "rows": rows, "summary": summary}
        fmt = d["export"]
        if fmt == "json":
            report["rows"] = [[_plain(v) for v in row] for row in rows]
            report["summary"] = {k: _plain(v) for k, v in summary.items()}
            return Response(report)
        render, content_type = FORMATS[fmt]
        log_action("report.exported", request=request, user=user, new={"report": name, "format": fmt})
        response = HttpResponse(render(report), content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{name}-{start}-{end}.{fmt}"'
        response["Cache-Control"] = "no-store"
        return response
