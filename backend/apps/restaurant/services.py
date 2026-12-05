from decimal import Decimal

from django.db import transaction

from apps.audit_logs.service import log_action
from apps.cashiering import ledger
from apps.guestcare.services import notify, notify_user
from apps.frontdesk import services as fd
from apps.frontdesk.models import Folio, FolioLine
from apps.operations.services import active_stay_in_room
from apps.reservations.services import BookingError

from .models import Order, OrderItem

FLOW = {"placed": {"preparing", "cancelled"}, "preparing": {"ready", "cancelled"}, "ready": {"served", "cancelled"}}


def _require_enabled(tenant):
    if not tenant.settings.get("restaurant_enabled"):
        raise BookingError("The restaurant module is not enabled for this hotel.")


@transaction.atomic
def place_order(*, tenant, branch, lines, user, room=None, table="", notes="", request=None):
    """lines: [(MenuItem, quantity, notes)]. Prices are taken from the menu."""
    _require_enabled(tenant)
    if not lines:
        raise BookingError("Add at least one item.")
    for item, qty, _ in lines:
        if item.tenant_id != tenant.pk or not item.is_available:
            raise BookingError(f"{item.name} is not available.")
    order = Order.objects.create(tenant=tenant, branch=branch, room=room, table=table, notes=notes, created_by=user,
                                 total=sum((i.price * q for i, q, _ in lines), Decimal("0")))
    OrderItem.objects.bulk_create([OrderItem(order=order, item=i, quantity=q, unit_price=i.price, notes=n) for i, q, n in lines])
    notify(tenant=tenant, branch=branch, permission="orders.manage", kind="order_placed", exclude=user,
           title="New restaurant order", body=table or (f"Room {room.number}" if room else ""))
    log_action("order.placed", request=request, user=user, tenant=tenant, branch=branch, resource=order,
               new={"total": str(order.total)})
    return order


def _lock(order):
    return Order.objects.select_for_update().get(pk=order.pk)


@transaction.atomic
def set_status(order, status, *, user, request=None):
    order = _lock(order)
    if status not in FLOW.get(order.status, set()):
        raise BookingError(f"Cannot move an order from '{order.status}' to '{status}'.")
    if status == "cancelled" and (order.folio_line_id or order.paid):
        raise BookingError("A settled order cannot be cancelled.")
    old, order.status = order.status, status
    order.save(update_fields=["status", "updated_at"])
    if status == "ready" and order.created_by_id != getattr(user, "pk", None):
        notify_user(order.created_by, "order_ready", "Order ready to serve", order.table)
    log_action("order.status", request=request, user=user, branch=order.branch, resource=order,
               previous={"status": old}, new={"status": status})
    return order


def _require_unsettled(order):
    if order.status == "cancelled" or order.settlement != "unpaid":
        raise BookingError("This order cannot be settled.")


@transaction.atomic
def charge_to_room(order, *, user, request=None):
    order = _lock(order)
    _require_unsettled(order)
    stay = active_stay_in_room(order.room).first() if order.room_id else None
    folio = Folio.objects.select_for_update().filter(reservation=stay, status="open").first() if stay else None
    if folio is None:
        raise BookingError("There is no checked-in guest in that room.")
    order.folio_line = fd.post_line(folio, FolioLine.Kind.RESTAURANT, f"Restaurant order ({order.items.count()} item(s))",
                                    order.total, user=user)
    order.save(update_fields=["folio_line", "updated_at"])
    log_action("order.charged_to_room", request=request, user=user, branch=order.branch, resource=order)
    return order


@transaction.atomic
def pay_order(order, *, user, method, reference="", request=None):
    order = _lock(order)
    _require_unsettled(order)
    if not order.total:
        raise BookingError("There is nothing to pay on this order.")
    ledger.record(sale={"order": order}, amount=order.total, method=method, reference=reference, user=user)
    log_action("order.paid", request=request, user=user, branch=order.branch, resource=order,
               new={"method": method, "amount": str(order.total)})
    return order
