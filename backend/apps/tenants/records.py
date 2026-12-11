"""Global data management: the platform views, corrects, removes and restores hotels' records, with a reason and a history.

Only the modules listed here, and only the fields listed, can be touched. Money records (payments, invoices, folios,
withdrawals, refunds) are deliberately absent: they are corrected through their own void and reversal flows so their
history stays whole. Removal is always a soft removal (the record is switched off and can be restored), never a delete.
"""
from django.apps import apps
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.security import revoke_sessions
from apps.audit_logs.service import log_action
from apps.core.permissions import IsPlatformAdmin, PasswordChangeNotPending

from .models import RecordHistory, Tenant

MODULES = {  # key: (model, title, editable fields, how to describe one)
    "branches": ("tenants.Branch", "Branches", ["name", "code", "address", "city", "phone", "email"], lambda o: o.name),
    "staff": ("accounts.User", "Staff", ["full_name", "phone"], lambda o: o.full_name or o.email),
    "customers": ("accounts.User", "Customers", ["full_name", "phone"], lambda o: o.full_name or o.email),
    "room-categories": ("rooms.RoomCategory", "Room categories", ["name", "description", "base_price"], lambda o: o.name),
    "rooms": ("rooms.Room", "Rooms", ["name", "floor", "description", "price_per_night", "smoking_allowed", "extra_bed_available"], lambda o: f"Room {o.number}"),
    "beds": ("rooms.Bed", "Beds", ["label", "price_per_night"], lambda o: o.label),
    "services": ("operations.Service", "Services", ["name", "category", "description", "price"], lambda o: o.name),
    "qr-codes": ("operations.QRCode", "QR codes", ["label"], lambda o: o.label or o.kind),
    "venues": ("events.Venue", "Venues", ["name", "description", "capacity", "price_per_day"], lambda o: o.name),
    "suppliers": ("inventory.Supplier", "Suppliers", ["name", "category", "contact_name", "phone", "email"], lambda o: o.name),
    "inventory-items": ("inventory.InventoryItem", "Inventory items", ["name", "category", "unit", "min_level"], lambda o: o.name),
    "promotions": ("marketing.Promotion", "Promotions", ["name", "description", "valid_from", "valid_to", "min_amount", "usage_limit", "show_on_website"], lambda o: o.name),
    "rate-rules": ("marketing.RateRule", "Rate rules", ["name", "start_date", "end_date", "value"], lambda o: o.name),
    "corporate-accounts": ("marketing.CorporateAccount", "Corporate accounts", ["name", "contact_name", "email", "phone", "discount_percent", "address", "tax_number"], lambda o: o.name),
    "packages": ("marketing.Package", "Packages", ["name", "description", "price", "room_discount_percent", "show_on_website"], lambda o: o.name),
}


def model_of(key):
    if key not in MODULES:
        raise NotFound("No such module.")
    return apps.get_model(MODULES[key][0])


def queryset(key):
    qs = model_of(key)._base_manager.filter(tenant__isnull=False).select_related("tenant")
    if key == "staff":
        qs = qs.filter(is_customer=False, is_platform_admin=False)
    if key == "customers":
        qs = qs.filter(is_customer=True)
    return qs


def snapshot(key, obj):
    return {f: str(getattr(obj, f)) if getattr(obj, f) is not None else None for f in MODULES[key][2]}


def row(key, obj):
    return {"id": str(obj.pk), "module": key, "label": MODULES[key][3](obj), "tenant": str(obj.tenant_id), "hotel": obj.tenant.name,
            "is_active": obj.is_active, "values": snapshot(key, obj)}


def editor(key):
    model = model_of(key)
    fields = MODULES[key][2]
    meta = type("Meta", (), {"model": model, "fields": fields})
    return type("RecordEditor", (serializers.ModelSerializer,), {"Meta": meta})


def _note(key, obj, action, reason, user, previous=None, new=None):
    RecordHistory.objects.create(tenant=obj.tenant, module=key, record_id=str(obj.pk), label=MODULES[key][3](obj)[:200], action=action,
                                 previous=previous or {}, new=new or {}, reason=reason[:300], by=user)
    log_action(f"record.{action}", user=user, tenant=obj.tenant, resource=obj, previous=previous, new={**(new or {}), "reason": reason[:300]})


def _flag(obj):
    return ["is_active"] + (["updated_at"] if hasattr(obj, "updated_at") else [])


def _need_reason(reason):
    if not (reason or "").strip():
        raise ValidationError({"reason": "Say why."})


@transaction.atomic
def edit(key, obj, data, *, reason, user):
    _need_reason(reason)
    ser = editor(key)(obj, data={k: v for k, v in data.items() if k in MODULES[key][2]}, partial=True)
    ser.is_valid(raise_exception=True)
    before = snapshot(key, obj)
    obj = ser.save()
    _note(key, obj, "edit", reason, user, previous=before, new=snapshot(key, obj))
    return obj


@transaction.atomic
def remove(key, obj, *, reason, user):
    _need_reason(reason)
    if not obj.is_active:
        raise ValidationError({"detail": "Already removed."})
    if key == "branches" and obj.is_main:
        raise ValidationError({"detail": "The main branch cannot be removed."})
    obj.is_active = False
    obj.save(update_fields=_flag(obj))
    if key in ("staff", "customers"):
        revoke_sessions(obj)  # nobody stays signed in as a removed account
    _note(key, obj, "delete", reason, user)
    return obj


@transaction.atomic
def restore(key, obj, *, reason, user):
    _need_reason(reason)
    if obj.is_active:
        raise ValidationError({"detail": "This record is not removed."})
    if obj.tenant.status == Tenant.Status.DELETED:
        raise ValidationError({"detail": "Restore the hotel first."})
    obj.is_active = True
    obj.save(update_fields=_flag(obj))
    _note(key, obj, "restore", reason, user)
    return obj


class Base(APIView):
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    def record(self, module, pk):
        obj = queryset(module).filter(pk=pk).first()
        if not obj:
            raise NotFound("No such record.")
        return obj


class ModulesView(Base):
    @extend_schema(responses={200: dict})
    def get(self, request):
        return Response([{"key": k, "title": v[1], "fields": v[2]} for k, v in MODULES.items()])


class RecordsView(Base):
    @extend_schema(responses={200: dict})
    def get(self, request):
        p = request.query_params
        module = p.get("module", "")
        model_of(module)
        qs = queryset(module).order_by("tenant__name", "-created_at")
        if p.get("tenant"):
            qs = qs.filter(tenant_id=p["tenant"])
        qs = qs.filter(is_active=False) if p.get("removed") == "1" else qs.filter(is_active=True)
        if p.get("search"):
            from django.db.models import Q
            q = Q()
            for f in MODULES[module][2][:3]:
                q |= Q(**{f"{f}__icontains": p["search"]})
            qs = qs.filter(q)
        page = max(int(p.get("page", 1) or 1), 1)
        size = 25
        return Response({"count": qs.count(), "results": [row(module, o) for o in qs[(page - 1) * size: page * size]]})


class RecordView(Base):
    @extend_schema(operation_id="platform_record_detail", responses={200: dict})
    def get(self, request, module, pk):
        obj = self.record(module, pk)
        history = RecordHistory.objects.filter(module=module, record_id=str(obj.pk)).select_related("by")
        return Response({**row(module, obj), "history": [{"action": h.action, "previous": h.previous, "new": h.new, "reason": h.reason,
                                                          "by": h.by.email if h.by else "", "at": h.created_at} for h in history]})

    @extend_schema(request=dict, responses={200: dict})
    def patch(self, request, module, pk):
        obj = self.record(module, pk)
        return Response(row(module, edit(module, obj, request.data, reason=str(request.data.get("reason", "")), user=request.user)))


class RemoveView(Base):
    @extend_schema(request=dict, responses={200: dict})
    def post(self, request, module, pk):
        return Response(row(module, remove(module, self.record(module, pk), reason=str(request.data.get("reason", "")), user=request.user)))


class RestoreView(Base):
    @extend_schema(request=dict, responses={200: dict})
    def post(self, request, module, pk):
        return Response(row(module, restore(module, self.record(module, pk), reason=str(request.data.get("reason", "")), user=request.user)))


class RemovalsView(Base):
    """Every removal, newest first, and whether it can still be restored."""

    @extend_schema(responses={200: dict})
    def get(self, request):
        out = []
        for h in RecordHistory.objects.filter(action="delete").select_related("tenant", "by")[:200]:
            obj = queryset(h.module).filter(pk=h.record_id).first() if h.module in MODULES else None
            out.append({"module": h.module, "hotel": h.tenant.name, "label": h.label, "record_id": h.record_id, "reason": h.reason,
                        "by": h.by.email if h.by else "", "at": h.created_at, "type": "soft", "restorable": bool(obj and not obj.is_active)})
        return Response(out)
