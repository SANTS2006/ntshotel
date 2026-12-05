"""Housekeeping, maintenance and guest service request workflows. All state changes are atomic and audited."""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.audit_logs.service import log_action
from apps.frontdesk import services as fd
from apps.frontdesk.models import Folio, FolioLine
from apps.guestcare.services import notify, notify_user
from apps.reservations.models import Reservation, ReservationRoom
from apps.rooms.models import Room, RoomBlock

from .models import HousekeepingTask, MaintenanceTicket, Priority, ServiceRequest, ServiceRequestItem

BookingError = fd.BookingError
HK = HousekeepingTask.Status
MT = MaintenanceTicket.Status
BLOCK_DAYS = 3650  # open-ended until the ticket is closed
OWN_ROOM_STATES = (Room.Status.DIRTY, Room.Status.CLEANING)  # states housekeeping is allowed to move on from


def _lock_room(room_id):
    return Room.objects.select_for_update().get(pk=room_id)


def _set_room(room, status):
    if room.status != status:
        room.status = status
        room.save(update_fields=["status", "updated_at"])


def _has_critical_fault(room, exclude=None):
    qs = MaintenanceTicket.objects.filter(room=room, priority=Priority.CRITICAL, status__in=MaintenanceTicket.OPEN)
    return qs.exclude(pk=getattr(exclude, "pk", None)).exists()


def check_assignee(user, tenant, branch, permissions):
    if user.tenant_id != tenant.pk or not user.is_active or (user.branch_id and user.branch_id != branch.pk):
        raise BookingError("That staff member cannot be assigned here.")
    if not any(user.has_role_permission(p) for p in permissions):
        raise BookingError("That staff member's role cannot do this work.")


# ---------------------------------------------------------------- housekeeping
@transaction.atomic
def ensure_task(room, *, instructions="", priority=Priority.NORMAL):
    """Create the cleaning task for a room unless one is already open."""
    _lock_room(room.pk)
    task = HousekeepingTask.objects.filter(room=room, status__in=HousekeepingTask.OPEN).first()
    if task:
        if task.status == HK.CLEANED:  # room got dirty again before inspection
            task.status = HK.ASSIGNED if task.assigned_to_id else HK.PENDING
            task.save(update_fields=["status", "updated_at"])
        return task
    return HousekeepingTask.objects.create(tenant=room.tenant, branch=room.branch, room=room,
                                           instructions=instructions[:500], priority=priority)


def _lock_task(task):
    return HousekeepingTask.objects.select_for_update().select_related("tenant", "branch").get(pk=task.pk)


@transaction.atomic
def assign_task(task, assignee, *, user, request=None):
    task = _lock_task(task)
    if task.status not in (HK.PENDING, HK.ASSIGNED):
        raise BookingError("Only pending or assigned tasks can be (re)assigned.")
    check_assignee(assignee, task.tenant, task.branch, ["housekeeping.work", "housekeeping.manage"])
    task.assigned_to, task.status = assignee, HK.ASSIGNED
    task.save(update_fields=["assigned_to", "status", "updated_at"])
    if assignee.pk != getattr(user, "pk", None):
        notify_user(assignee, "task_assigned", "Cleaning task assigned to you", f"Room {task.room.number}")
    log_action("housekeeping.assigned", request=request, user=user, tenant=task.tenant, branch=task.branch, resource=task)
    return task


@transaction.atomic
def start_task(task, *, user, request=None):
    task = _lock_task(task)
    if task.status not in (HK.PENDING, HK.ASSIGNED):
        raise BookingError("This task cannot be started.")
    task.status, task.started_at = HK.IN_PROGRESS, timezone.now()
    task.assigned_to = task.assigned_to or user
    task.save()
    room = _lock_room(task.room_id)
    if room.status == Room.Status.DIRTY:  # stay-over cleaning of an occupied room leaves it occupied
        _set_room(room, Room.Status.CLEANING)
    log_action("housekeeping.started", request=request, user=user, tenant=task.tenant, branch=task.branch, resource=task)
    return task


def _release(room):
    if room.status in OWN_ROOM_STATES:
        _set_room(room, Room.Status.MAINTENANCE if _has_critical_fault(room) else Room.Status.AVAILABLE)


@transaction.atomic
def complete_cleaning(task, *, user, notes="", request=None):
    task = _lock_task(task)
    if task.status != HK.IN_PROGRESS:
        raise BookingError("Start the task before completing it.")
    task.cleaned_at, task.notes = timezone.now(), notes
    if task.tenant.settings.get("housekeeping_inspection_required", True):
        task.status = HK.CLEANED
    else:
        task.status = HK.DONE
        _release(_lock_room(task.room_id))
    task.save()
    log_action("housekeeping.cleaned", request=request, user=user, tenant=task.tenant, branch=task.branch, resource=task)
    return task


@transaction.atomic
def inspect_task(task, passed, *, user, notes="", request=None):
    task = _lock_task(task)
    if task.status != HK.CLEANED:
        raise BookingError("Only cleaned rooms can be inspected.")
    room = _lock_room(task.room_id)
    task.inspected_by, task.inspected_at = user, timezone.now()
    if notes:
        task.notes = f"{task.notes}\nInspection: {notes}".strip()
    if passed:
        task.status = HK.DONE
        _release(room)
    else:
        task.status = HK.ASSIGNED if task.assigned_to_id else HK.PENDING
        if room.status == Room.Status.CLEANING:
            _set_room(room, Room.Status.DIRTY)
    task.save()
    log_action("housekeeping.inspected", request=request, user=user, tenant=task.tenant, branch=task.branch,
               resource=task, new={"passed": passed})
    return task


# ---------------------------------------------------------------- maintenance
def _block_room(ticket):
    """Critical faults take the room off sale immediately, even while a guest is still in it."""
    if not ticket.room_id or ticket.priority != Priority.CRITICAL or ticket.block_id:
        return
    room = _lock_room(ticket.room_id)
    today = timezone.localdate()
    ticket.block = RoomBlock.objects.create(
        tenant=ticket.tenant, branch=ticket.branch, room=room, kind="maintenance", start_date=today,
        end_date=today + timedelta(days=BLOCK_DAYS), reason=f"Critical fault: {ticket.category}")
    ticket.save(update_fields=["block", "updated_at"])
    if room.status != Room.Status.OCCUPIED:
        _set_room(room, Room.Status.MAINTENANCE)


def _unblock_room(ticket):
    if ticket.block_id:
        ticket.block.delete()
        ticket.block = None
        ticket.save(update_fields=["block", "updated_at"])
    if not ticket.room_id or _has_critical_fault(ticket.room, exclude=ticket):
        return
    room = _lock_room(ticket.room_id)
    if room.status == Room.Status.MAINTENANCE:
        _set_room(room, Room.Status.DIRTY)  # goes through housekeeping before it is sold again
        ensure_task(room, instructions="Clean after maintenance work")


def affected_reservations(ticket):
    if not ticket.block_id:
        return []
    return list(ReservationRoom.objects.filter(room_id=ticket.room_id, is_active=True, check_out__gt=timezone.localdate())
                .exclude(reservation__status=Reservation.Status.CHECKED_IN)
                .values_list("reservation__reference", flat=True).distinct())


@transaction.atomic
def report_fault(*, tenant, branch, user, category, description, room=None, location="", priority=Priority.NORMAL,
                 image=None, request=None):
    if room is not None and (room.tenant_id != tenant.pk or room.branch_id != branch.pk):
        raise BookingError("Invalid room.")
    if room is None and not location:
        raise BookingError("Give a room or a location.")
    ticket = MaintenanceTicket.objects.create(
        tenant=tenant, branch=branch, room=room, location=location, category=category, description=description,
        priority=priority, reported_by=user, image=image or "")
    _block_room(ticket)
    notify(tenant=tenant, branch=branch, permission="maintenance.manage", kind="maintenance_reported", exclude=user,
           title="Critical fault reported" if priority == Priority.CRITICAL else "Fault reported",
           body=f"{category}: {f'Room {room.number}' if room else location}")
    log_action("maintenance.reported", request=request, user=user, tenant=tenant, branch=branch, resource=ticket,
               new={"priority": priority, "category": category})
    return ticket


def _lock_ticket(ticket):
    t = MaintenanceTicket.objects.select_for_update().get(pk=ticket.pk)
    if t.status not in MaintenanceTicket.OPEN:
        raise BookingError("This ticket is already closed.")
    return t


@transaction.atomic
def update_ticket(ticket, *, user, assignee=None, priority=None, scheduled_for=None, request=None):
    ticket = _lock_ticket(ticket)
    if assignee is not None:
        check_assignee(assignee, ticket.tenant, ticket.branch, ["maintenance.work", "maintenance.manage"])
        ticket.assigned_to = assignee
        if ticket.status == MT.REPORTED:
            ticket.status = MT.ASSIGNED
        if assignee.pk != getattr(user, "pk", None):
            notify_user(assignee, "task_assigned", "Maintenance job assigned to you", ticket.category)
    if scheduled_for is not None:
        ticket.scheduled_for = scheduled_for
    was_critical = ticket.priority == Priority.CRITICAL
    if priority is not None:
        ticket.priority = priority
    ticket.save()
    if ticket.priority == Priority.CRITICAL:
        _block_room(ticket)
    elif was_critical:
        _unblock_room(ticket)
    log_action("maintenance.updated", request=request, user=user, tenant=ticket.tenant, branch=ticket.branch,
               resource=ticket, new={"status": ticket.status, "priority": ticket.priority})
    return ticket


@transaction.atomic
def start_ticket(ticket, *, user, request=None):
    ticket = _lock_ticket(ticket)
    ticket.status = MT.IN_PROGRESS
    ticket.assigned_to = ticket.assigned_to or user
    ticket.save()
    log_action("maintenance.started", request=request, user=user, tenant=ticket.tenant, branch=ticket.branch, resource=ticket)
    return ticket


@transaction.atomic
def close_ticket(ticket, *, user, cancelled=False, resolution="", cost=Decimal("0"), materials="", request=None):
    ticket = _lock_ticket(ticket)
    ticket.status = MT.CANCELLED if cancelled else MT.COMPLETED
    ticket.resolution, ticket.cost, ticket.materials = resolution, cost, materials
    ticket.completed_at = timezone.now()
    ticket.save()
    _unblock_room(ticket)
    log_action(f"maintenance.{ticket.status}", request=request, user=user, tenant=ticket.tenant, branch=ticket.branch,
               resource=ticket, new={"cost": str(cost)})
    return ticket


# ---------------------------------------------------------------- guest service requests
@transaction.atomic
def create_request(*, tenant, branch, kind, room=None, reservation=None, notes="", items=(), source="staff", user=None,
                   request=None):
    """items: [(Service, quantity)]. Prices come from the catalogue, never from the caller."""
    if items and reservation is None:
        raise BookingError("Chargeable items need an active stay.")
    if kind == ServiceRequest.Kind.ORDER and not items:
        raise BookingError("Choose at least one item.")
    for service, qty in items:
        if service.tenant_id != tenant.pk or not service.is_active:
            raise BookingError("That service is not available.")
        if not 1 <= qty <= 50:
            raise BookingError("Quantity must be between 1 and 50.")
    obj = ServiceRequest.objects.create(tenant=tenant, branch=branch, room=room, reservation=reservation, kind=kind,
                                        notes=notes[:500], source=source,
                                        total=sum((s.price * q for s, q in items), Decimal("0")))
    ServiceRequestItem.objects.bulk_create(
        [ServiceRequestItem(request=obj, service=s, quantity=q, unit_price=s.price) for s, q in items])
    permission = {"housekeeping": "housekeeping.manage", "maintenance": "maintenance.manage"}.get(kind, "checkin.manage")
    notify(tenant=tenant, branch=branch, permission=permission, kind="service_request", exclude=user,
           title=f"Guest request: {kind.replace('_', ' ')}", body=f"Room {room.number}" if room else "")
    log_action("service_request.created", request=request, user=user, tenant=tenant, branch=branch, resource=obj,
               new={"kind": kind, "source": source})
    return obj


NEXT = {"new": {"accepted", "cancelled"}, "accepted": {"in_progress", "completed", "cancelled"},
        "in_progress": {"completed", "cancelled"}}


@transaction.atomic
def advance_request(obj, status, *, user, request=None):
    """Completing a chargeable request posts it to the guest folio exactly once."""
    obj = ServiceRequest.objects.select_for_update().get(pk=obj.pk)
    if status not in NEXT.get(obj.status, set()):
        raise BookingError(f"Cannot move a request from '{obj.status}' to '{status}'.")
    if status == "completed" and obj.total > 0 and obj.folio_line_id is None:
        folio = Folio.objects.select_for_update().filter(reservation_id=obj.reservation_id, status=Folio.Status.OPEN).first()
        if folio is None:
            raise BookingError("The guest has no open folio; collect payment directly and cancel this request.")
        food = obj.items.filter(service__category="food").exists()
        summary = ", ".join(f"{i.quantity}x {i.service.name}" for i in obj.items.select_related("service"))
        obj.folio_line = fd.post_line(folio, FolioLine.Kind.RESTAURANT if food else FolioLine.Kind.SERVICE,
                                      summary, obj.total, user=user)
    old, obj.status = obj.status, status
    obj.save()
    log_action("service_request.status", request=request, user=user, tenant=obj.tenant, branch=obj.branch, resource=obj,
               previous={"status": old}, new={"status": status})
    return obj


def active_stay_in_room(room):
    return Reservation.objects.filter(status=Reservation.Status.CHECKED_IN, allocations__room=room,
                                      allocations__is_active=True).distinct()
