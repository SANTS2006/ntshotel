"""Staff accounts, attendance and leave. The role rules here are the guard against privilege escalation."""
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts import mfa
from apps.accounts.models import InvitationToken, User
from apps.accounts.security import notify_security_change, revoke_sessions
from apps.audit_logs.service import log_action
from apps.guestcare.services import notify, notify_user
from apps.reservations.services import BookingError
from apps.tenants import services as tenant_services

from .models import PerformanceReview, Attendance, Employee, LeaveRequest
from .rota import check_entitlement, working_dates

# A role carrying any of these can only be granted or managed by someone who holds them too.
SENSITIVE = {"roles.manage", "settings.manage", "branches.manage", "staff.manage", "payroll.manage", "payroll.view_all",
             "payments.refund", "accounting.view", "reports.view_all", "audit.view", "website.manage"}


def can_manage_role(actor, role):
    # the right to take the hotel's money out is only ever handed on by someone who has it
    if role is not None and "payments.withdraw" in (role.permissions or []) \
            and not actor.has_role_permission("payments.withdraw"):
        return False
    if actor.has_role_permission("roles.manage"):
        return True
    if role is None:
        return False
    held = set(actor.role.permissions or []) if actor.role_id else set()
    return set(role.permissions or []) & SENSITIVE <= held


def can_manage_person(actor, target):
    """Every role they could switch into must be one the actor may manage, not only the active one."""
    return all(can_manage_role(actor, role) for role in target.assigned_roles() or [None])


def assignable(actor, role, branch):
    if role.tenant_id != actor.tenant_id or not can_manage_role(actor, role):
        raise BookingError("You cannot assign that role.")
    if branch is not None and branch.tenant_id != actor.tenant_id:
        raise BookingError("Invalid branch.")
    if actor.branch_id and (branch is None or branch.pk != actor.branch_id):
        raise BookingError("You can only manage staff in your own branch.")


def _manageable(actor, target):
    if target.pk == actor.pk:
        raise BookingError("You cannot change your own account here.")
    if not can_manage_person(actor, target):
        raise BookingError("You cannot manage this staff member.")


@transaction.atomic
def create_staff(*, actor, email, full_name, role, branch=None, phone="", extra_roles=(), request=None):
    for each in (role, *extra_roles):
        assignable(actor, each, branch)
    if User.objects.filter(tenant=actor.tenant, email__iexact=email).exists():
        raise BookingError("An account with this email already exists at this hotel.")
    user, _ = tenant_services.create_staff_user(tenant=actor.tenant, email=email, full_name=full_name, role=role,
                                                branch=branch, phone=phone)
    user.roles.set([role, *extra_roles])
    log_action("staff.created", request=request, user=actor, branch=branch, resource=user, new={"role": role.code})
    return user


@transaction.atomic
def update_staff(target, *, actor, role=None, branch=..., full_name=None, phone=None, request=None):
    _manageable(actor, target)
    new_role = role or target.role
    new_branch = target.branch if branch is ... else branch
    assignable(actor, new_role, new_branch)
    previous = {"role": target.role.code if target.role else None, "branch": str(target.branch_id)}
    target.role, target.branch = new_role, new_branch
    target.full_name = target.full_name if full_name is None else full_name
    target.phone = target.phone if phone is None else phone
    target.save(update_fields=["role", "branch", "full_name", "phone"])
    if role is not None:
        target.roles.set([role])  # naming one role replaces the whole list; set_roles keeps several
    log_action("staff.updated", request=request, user=actor, resource=target, previous=previous,
               new={"role": new_role.code, "branch": str(target.branch_id)})
    return target


@transaction.atomic
def set_roles(target, *, actor, roles, request=None):
    """Which roles a person may switch between. The active one stays active while it is still listed."""
    held = target.assigned_roles()
    kept = {r.pk for r in roles}
    if target.pk == actor.pk:
        # your own list may only grow, and only with roles that give nothing you cannot already do
        mine = {p for r in held for p in (r.permissions or [])}
        added = [r for r in roles if r.pk not in {h.pk for h in held}]
        if any(h.pk not in kept for h in held) or any(set(r.permissions or []) - mine for r in added):
            raise BookingError("On your own account you can only add roles that give you nothing new.")
    else:
        _manageable(actor, target)
        added = roles
    for role in added:
        assignable(actor, role, target.branch)
    previous = [r.code for r in held]
    target.roles.set(roles)
    if target.role_id not in kept:
        target.role = roles[0]
        target.save(update_fields=["role"])
    log_action("staff.roles_changed", request=request, user=actor, resource=target,
               previous={"roles": previous}, new={"roles": [r.code for r in roles]})
    return target


@transaction.atomic
def deactivate(target, *, actor, request=None):
    _manageable(actor, target)
    target.is_active = False
    target.save(update_fields=["is_active"])
    InvitationToken.objects.filter(user=target, used_at__isnull=True).update(used_at=timezone.now())  # no self-reactivation
    log_action("staff.deactivated", request=request, user=actor, resource=target)
    return target


@transaction.atomic
def reactivate(target, *, actor, request=None):
    _manageable(actor, target)
    if target.must_change_password:
        raise BookingError("This person never finished onboarding. Resend the invitation instead.")
    target.is_active = True
    target.save(update_fields=["is_active"])
    log_action("staff.reactivated", request=request, user=actor, resource=target)
    return target


@transaction.atomic
def resend_invitation(target, *, actor, request=None):
    _manageable(actor, target)
    if not target.must_change_password:
        raise BookingError("This person has already finished onboarding.")
    pwd = tenant_services.temp_password(target.tenant.name)
    target.set_password(pwd)
    target.temp_password_expires_at = timezone.now() + timedelta(hours=settings.TEMP_PASSWORD_TTL_HOURS)
    target.save(update_fields=["password", "temp_password_expires_at"])
    raw = InvitationToken.issue(target, settings.INVITATION_TTL_HOURS)
    tenant_services._send_invite_email(target.tenant, target, pwd, raw)
    log_action("staff.invitation_resent", request=request, user=actor, resource=target)
    return target


@transaction.atomic
def reset_two_step(target, *, actor, request=None):
    """For someone who lost their authenticator and recovery codes. Also signs them out."""
    _manageable(actor, target)
    if not target.mfa_enabled:
        raise BookingError("Two-step sign-in is not on for this person.")
    mfa.clear(target)
    revoke_sessions(target)
    log_action("staff.two_step_reset", request=request, user=actor, resource=target)
    notify_security_change(target, "Two-step sign-in was turned off by an administrator")
    return target


def own_employee(user):
    employee = Employee.objects.filter(Q(end_date__isnull=True) | Q(end_date__gte=timezone.localdate()), user=user).first()
    if employee is None:
        raise BookingError("You do not have an employee record yet.")
    return employee


def clock_in(user):
    employee = own_employee(user)
    try:
        with transaction.atomic():
            return Attendance.objects.create(tenant=employee.tenant, employee=employee, clock_in=timezone.now())
    except IntegrityError as exc:
        raise BookingError("You are already clocked in.") from exc


@transaction.atomic
def clock_out(user):
    record = Attendance.objects.select_for_update().filter(employee__user=user, clock_out__isnull=True).first()
    if record is None:
        raise BookingError("You are not clocked in.")
    record.clock_out = timezone.now()
    record.save(update_fields=["clock_out", "updated_at"])
    return record


@transaction.atomic
def request_leave(user, *, kind, start_date, end_date, reason=""):
    employee = Employee.objects.select_for_update().get(pk=own_employee(user).pk)
    if end_date < start_date:
        raise BookingError("Leave cannot end before it starts.")
    if employee.leave_requests.filter(status__in=["pending", "approved"], start_date__lte=end_date,
                                      end_date__gte=start_date).exists():
        raise BookingError("You already have leave requested for some of those dates.")
    check_entitlement(employee, kind, start_date, end_date, ["approved", "pending"])
    leave = LeaveRequest.objects.create(tenant=employee.tenant, employee=employee, kind=kind, start_date=start_date,
                                        end_date=end_date, reason=reason)
    notify(tenant=employee.tenant, branch=user.branch, permission="staff.manage", kind="leave_requested", exclude=user,
           title="Leave request", body=f"{user.full_name or user.email}: {start_date} to {end_date}")
    return leave


@transaction.atomic
def decide_leave(leave, approve, *, actor, request=None):
    leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
    if leave.status != "pending":
        raise BookingError("This request has already been decided.")
    if leave.employee.user_id == actor.pk:
        raise BookingError("You cannot decide your own leave.")
    if approve:  # the entitlement may have been lowered since the request
        check_entitlement(leave.employee, leave.kind, leave.start_date, leave.end_date, ["approved"])
    leave.status = "approved" if approve else "rejected"
    if approve:
        leave.counted = [d.isoformat() for d in working_dates(leave.employee, leave.start_date, leave.end_date)]
    leave.decided_by, leave.decided_at = actor, timezone.now()
    leave.save()
    notify_user(leave.employee.user, "leave_decided", f"Your leave was {leave.status}", f"{leave.start_date} to {leave.end_date}")
    log_action(f"leave.{leave.status}", request=request, user=actor, resource=leave)
    return leave


@transaction.atomic
def cancel_leave(leave, *, user):
    leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
    if leave.status != "pending":
        raise BookingError("Only pending requests can be cancelled.")
    leave.status = "cancelled"
    leave.save(update_fields=["status", "updated_at"])
    return leave


@transaction.atomic
def add_review(*, employee, actor, period_start, period_end, ratings, comments="", goals="", request=None):
    if employee.user_id == actor.pk:
        raise BookingError("You cannot review yourself.")
    if not can_manage_person(actor, employee.user):
        raise BookingError("You cannot review this staff member.")
    if period_end < period_start or period_end > timezone.localdate():
        raise BookingError("Review a period that has already happened.")
    if employee.reviews.filter(period_start__lte=period_end, period_end__gte=period_start).exists():
        raise BookingError("This person already has a review covering some of that period.")
    review = PerformanceReview.objects.create(tenant=employee.tenant, employee=employee, reviewer=actor,
                                              period_start=period_start, period_end=period_end, comments=comments,
                                              goals=goals, **ratings)
    notify_user(employee.user, "review_added", "You have a new performance review", f"{period_start} to {period_end}")
    log_action("staff.review_added", request=request, user=actor, resource=review, new={"overall": str(review.overall)})
    return review


@transaction.atomic
def remove_review(review, *, actor, request=None):
    review = PerformanceReview.objects.select_for_update(of=("self",)).select_related("employee__user").get(pk=review.pk)
    if review.acknowledged_at:
        raise BookingError("An acknowledged review is kept as a record.")
    if not can_manage_person(actor, review.employee.user) or review.employee.user_id == actor.pk:
        raise BookingError("You cannot change this review.")
    log_action("staff.review_removed", request=request, user=actor, resource=review,
               previous={"employee": str(review.employee_id), "overall": str(review.overall)})
    review.delete()


@transaction.atomic
def acknowledge_review(review, *, user, comment="", request=None):
    review = PerformanceReview.objects.select_for_update(of=("self",)).get(pk=review.pk)
    if review.acknowledged_at:
        raise BookingError("You have already acknowledged this review.")
    review.acknowledged_at, review.employee_comment = timezone.now(), comment
    review.save(update_fields=["acknowledged_at", "employee_comment", "updated_at"])
    log_action("staff.review_acknowledged", request=request, user=user, resource=review)
    return review
