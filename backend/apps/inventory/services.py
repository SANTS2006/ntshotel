from decimal import Decimal

from django.db import transaction

from apps.audit_logs.service import log_action
from apps.guestcare.services import notify, notify_user
from apps.reservations.services import BookingError

from .models import InventoryItem, PurchaseLine, PurchaseOrder, StockMovement, SupplierPayment


@transaction.atomic
def move_stock(item, kind, quantity, *, user, reason="", order=None, unit_cost=None, request=None):
    """`quantity` is positive, except for adjustments, where its sign is the direction."""
    item = InventoryItem.objects.select_for_update().get(pk=item.pk)
    if quantity == 0 or (kind != "adjustment" and quantity < 0):
        raise BookingError("Enter a valid quantity.")
    if kind in ("damaged", "expired", "adjustment") and not reason.strip():
        raise BookingError("Give a reason.")
    change = -quantity if kind in ("issued", "damaged", "expired") else quantity
    before, after = item.quantity, item.quantity + change
    if after < 0:
        raise BookingError(f"Only {item.quantity} {item.unit} of {item.name} in stock.")
    if unit_cost is None:
        unit_cost = item.average_cost
    elif change > 0:  # a purchase receipt: re-average
        item.average_cost = ((before * item.average_cost + change * unit_cost) / after).quantize(Decimal("0.0001"))
    item.quantity = after
    item.save(update_fields=["quantity", "average_cost", "updated_at"])
    StockMovement.objects.create(tenant=item.tenant, branch=item.branch, item=item, kind=kind, change=change,
                                 balance_after=after, reason=reason.strip(), purchase_order=order, user=user,
                                 unit_cost=unit_cost)
    if change < 0 and before > item.min_level >= after:  # notify once, when the level is crossed
        notify(tenant=item.tenant, branch=item.branch, permission="inventory.manage", kind="low_stock",
               title=f"Low stock: {item.name}", body=f"{after} {item.unit} left")
    if kind in ("damaged", "expired", "adjustment"):
        log_action(f"stock.{kind}", request=request, user=user, branch=item.branch, resource=item, new={"change": str(change)})
    return item


@transaction.atomic
def request_purchase(*, supplier, branch, lines, user, notes="", request=None):
    """lines: [(InventoryItem, quantity, unit_cost)]"""
    if not supplier.is_active or supplier.tenant_id != branch.tenant_id:
        raise BookingError("Invalid supplier.")
    if not lines or len({i.pk for i, _, _ in lines}) != len(lines):
        raise BookingError("List each item once.")
    if any(i.branch_id != branch.pk for i, _, _ in lines):
        raise BookingError("All items must belong to the same branch.")
    order = PurchaseOrder.objects.create(tenant=branch.tenant, branch=branch, supplier=supplier, requested_by=user, notes=notes)
    PurchaseLine.objects.bulk_create([PurchaseLine(order=order, item=i, quantity=q, unit_cost=c) for i, q, c in lines])
    log_action("purchase.requested", request=request, user=user, branch=branch, resource=order)
    notify(tenant=branch.tenant, branch=branch, permission="inventory.manage", kind="purchase_request",
           title="Purchase request awaiting approval", body=supplier.name)
    return order


def _lock(order):
    return PurchaseOrder.objects.select_for_update().get(pk=order.pk)


@transaction.atomic
def decide_purchase(order, approve, *, user, request=None):
    order = _lock(order)
    if order.status != "requested":
        raise BookingError("This request has already been decided.")
    if approve and order.requested_by_id == user.pk:
        raise BookingError("You cannot approve your own request.")
    order.status, order.approved_by = ("approved" if approve else "rejected"), user
    order.save(update_fields=["status", "approved_by", "updated_at"])
    if order.requested_by_id != user.pk:
        notify_user(order.requested_by, "purchase_decided", f"Your purchase request was {order.status}", order.supplier.name)
    log_action(f"purchase.{order.status}", request=request, user=user, branch=order.branch, resource=order)
    return order


@transaction.atomic
def receive_goods(order, received, *, user, invoice_number="", request=None):
    """received: {line_id: quantity}"""
    order = _lock(order)
    if order.status not in ("approved", "partial"):
        raise BookingError("Only approved orders can receive goods.")
    lines = {line.pk: line for line in order.lines.select_related("item")}
    if not received or not set(received) <= set(lines):
        raise BookingError("Unknown order line.")
    for line_id in sorted(received, key=lambda pk: lines[pk].item_id):  # stable item lock order
        line, quantity = lines[line_id], received[line_id]
        if quantity <= 0 or line.received_quantity + quantity > line.quantity:
            raise BookingError(f"Received quantity for {line.item.name} exceeds what is outstanding.")
        line.received_quantity += quantity
        line.save(update_fields=["received_quantity", "updated_at"])
        move_stock(line.item, "received", quantity, user=user, order=order, unit_cost=line.unit_cost,
                   reason="Purchase order")
    complete = all(line.received_quantity >= line.quantity for line in lines.values())
    order.status = "received" if complete else "partial"
    order.invoice_number = invoice_number or order.invoice_number
    order.save(update_fields=["status", "invoice_number", "updated_at"])
    log_action("purchase.goods_received", request=request, user=user, branch=order.branch, resource=order)
    return order


@transaction.atomic
def pay_supplier(order, *, amount, method, reference="", user, request=None):
    order = _lock(order)
    if amount > order.outstanding:
        raise BookingError("Payment exceeds what is owed for goods received.")
    if method != "cash" and not reference.strip():
        raise BookingError("A transaction reference is required for non-cash payments.")
    SupplierPayment.objects.create(tenant=order.tenant, branch=order.branch, order=order, amount=Decimal(amount),
                                   method=method, reference=reference.strip(), recorded_by=user)
    log_action("purchase.supplier_paid", request=request, user=user, branch=order.branch, resource=order,
               new={"amount": str(amount), "method": method})
    return order
