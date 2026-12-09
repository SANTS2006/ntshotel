"""Plans, subscriptions and the invoices hotels pay the platform. Plan limits and features are enforced here.

A hotel with no subscription is not limited (hotels that joined before plans existed keep working until the
platform admin assigns one). Nothing is charged automatically: invoices are raised and sent, and the platform
admin records the payment once the money has arrived by whatever route they agreed with the hotel.
"""
import calendar
import logging
from datetime import date, timedelta
from decimal import Decimal
from html import escape

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.notifications.email import platform_branded, send_email

from .models import FEATURES, BillingInvoice, Plan, Subscription, Tenant

log = logging.getLogger(__name__)
DUE_DAYS = 7
MONTHS = {Plan.Interval.MONTHLY: 1, Plan.Interval.QUARTERLY: 3, Plan.Interval.YEARLY: 12}
# the code folder of a view tells which feature of the plan it belongs to
FEATURE_OF_APP = {name: name for name in FEATURES}
LABELS = {"rooms": "rooms", "branches": "branches", "staff": "staff accounts"}


def add_months(day, months):
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def grace_days():
    return int(getattr(settings, "BILLING_GRACE_DAYS", 7))


def usage(tenant):
    from apps.accounts.models import User
    from apps.rooms.models import Room
    from .models import Branch
    return {"rooms": Room.objects.filter(tenant=tenant).count(),
            "branches": Branch.objects.filter(tenant=tenant).count(),
            "staff": User.objects.filter(tenant=tenant, role__isnull=False).count()}


def plan_of(tenant):
    sub = getattr(tenant, "subscription", None) if tenant else None
    return sub.plan if sub else None


def limit_of(plan, kind):
    return getattr(plan, f"max_{kind}") if plan else None


def check_limit(tenant, kind):
    """Refuse to add one more room, branch or staff account than the hotel's plan allows."""
    plan = plan_of(tenant)
    cap = limit_of(plan, kind)
    if cap is not None and usage(tenant)[kind] >= cap:
        raise ValidationError({"detail": f"Your {plan.name} plan allows {cap} {LABELS[kind]}. "
                                         "Ask the platform to move you to a bigger plan to add more."})


def feature_blocked(user, view):
    """The message to show when the view belongs to a feature the hotel's plan does not include, else None."""
    if user.is_platform_admin or not user.tenant_id:
        return None
    parts = view.__class__.__module__.split(".")
    feature = FEATURE_OF_APP.get(parts[1]) if len(parts) > 1 and parts[0] == "apps" else None
    if not feature:
        return None
    sub = getattr(user.tenant, "subscription", None)
    if sub and feature not in (sub.plan.features or []):
        return f"{FEATURES[feature]} is not part of your {sub.plan.name} plan."
    return None


# --- invoices --------------------------------------------------------------------------------------------
@transaction.atomic
def raise_invoice(*, tenant, amount, description, subscription=None, period=(None, None), due_on=None, notes="", currency=None):
    last = BillingInvoice.objects.select_for_update().aggregate(m=Max("sequence"))["m"] or 0
    seq = last + 1
    today = timezone.localdate()
    return BillingInvoice.objects.create(
        tenant=tenant, subscription=subscription, sequence=seq, number=f"{settings.PLATFORM_INVOICE_PREFIX}-{seq:06d}",
        description=description, period_start=period[0], period_end=period[1], amount=Decimal(amount),
        currency=currency or (subscription.plan.currency if subscription else tenant.currency),
        issued_on=today, due_on=due_on or today + timedelta(days=DUE_DAYS), notes=notes)


def invoice_html(inv):
    money = f"{inv.currency} {inv.amount:,.2f}"
    rows = [("Invoice", inv.number), ("Description", inv.description), ("Amount", money), ("Issued", inv.issued_on), ("Due", inv.due_on)]
    if inv.period_start:
        rows.insert(2, ("Period", f"{inv.period_start} to {inv.period_end}"))
    table = "".join(f'<tr><td style="padding:6px 16px 6px 0;color:#667">{k}</td><td style="padding:6px 0"><b>{escape(str(v))}</b></td></tr>' for k, v in rows)
    pay = (f"<p>To pay, contact {escape(settings.PLATFORM_CONTACT_EMAIL)} and quote <b>{inv.number}</b>.</p>" if inv.status != "paid" else "<p>Paid, thank you.</p>")
    return f"<p>Hello {escape(inv.tenant.name)},</p><table>{table}</table>{pay}"


def send_invoice(inv):
    """Email the invoice to the hotel, and mark it as sent."""
    to = inv.tenant.contact_email or ""
    if not to:
        raise ValidationError({"detail": "This hotel has no contact email to send the invoice to."})
    send_email(to, f"Invoice {inv.number} from {settings.PLATFORM_NAME}", platform_branded(f"Invoice {inv.number}", invoice_html(inv)))
    if inv.status == BillingInvoice.Status.DRAFT:
        inv.status = BillingInvoice.Status.SENT
    inv.sent_at = timezone.now()
    inv.save(update_fields=["status", "sent_at", "updated_at"])


@transaction.atomic
def mark_paid(inv, *, method="", reference=""):
    if inv.status in (BillingInvoice.Status.PAID, BillingInvoice.Status.VOID):
        raise ValidationError({"detail": f"This invoice is already {inv.status}."})
    inv.status, inv.paid_at, inv.payment_method, inv.payment_reference = BillingInvoice.Status.PAID, timezone.now(), method, reference
    inv.save()
    sub = inv.subscription
    if sub and sub.status in (Subscription.Status.PAST_DUE, Subscription.Status.SUSPENDED):
        if sub.status == Subscription.Status.SUSPENDED and not _other_overdue(sub, exclude=inv):
            Tenant.objects.filter(pk=sub.tenant_id, status=Tenant.Status.SUSPENDED).update(status=Tenant.Status.ACTIVE)
        if not _other_overdue(sub, exclude=inv):
            sub.status = Subscription.Status.ACTIVE
            sub.save(update_fields=["status", "updated_at"])
    return inv


def void(inv):
    if inv.status == BillingInvoice.Status.PAID:
        raise ValidationError({"detail": "A paid invoice cannot be voided."})
    inv.status = BillingInvoice.Status.VOID
    inv.save(update_fields=["status", "updated_at"])
    return inv


def _other_overdue(sub, exclude=None):
    qs = BillingInvoice.objects.filter(subscription=sub, status=BillingInvoice.Status.SENT, due_on__lt=timezone.localdate())
    return qs.exclude(pk=exclude.pk if exclude else None).exists()


# --- subscriptions ---------------------------------------------------------------------------------------
@transaction.atomic
def assign_plan(tenant, plan, *, price_override=None, start=None, notes=""):
    """Put a hotel on a plan (or move it). A new plan with a trial starts in trial; otherwise it starts paid-up to today."""
    start = start or timezone.localdate()
    sub = Subscription.objects.filter(tenant=tenant).first()
    if sub:
        sub.plan, sub.price_override, sub.notes = plan, price_override, notes or sub.notes
        sub.save()
        return sub
    trial_end = start + timedelta(days=plan.trial_days) if plan.trial_days else None
    return Subscription.objects.create(
        tenant=tenant, plan=plan, status=Subscription.Status.TRIALING if trial_end else Subscription.Status.ACTIVE,
        period_start=start, period_end=trial_end or start, trial_ends_at=trial_end, price_override=price_override, notes=notes)


def run_cycle(today=None):
    """Raise and send the invoice for each subscription whose paid period has ended; chase and suspend those that
    stay unpaid. Safe to run as often as you like."""
    today = today or timezone.localdate()
    made = chased = suspended = 0
    for sub in Subscription.objects.select_related("plan", "tenant").exclude(status__in=["cancelled"]):
        if sub.period_end <= today:
            if sub.cancel_at_period_end:
                sub.status = Subscription.Status.CANCELLED
                sub.save(update_fields=["status", "updated_at"])
                continue
            start = sub.period_end
            end = add_months(start, MONTHS[sub.plan.interval])
            if sub.price > 0 and not BillingInvoice.objects.filter(subscription=sub, period_start=start).exists():
                inv = raise_invoice(tenant=sub.tenant, subscription=sub, amount=sub.price, period=(start, end),
                                    description=f"{sub.plan.name} plan, {start} to {end}")
                try:
                    send_invoice(inv)
                except Exception:  # noqa: BLE001 - no contact email, or the mail provider is down: the draft stays to resend
                    log.warning("Invoice %s was raised but not emailed", inv.number)
                made += 1
            sub.period_start, sub.period_end, sub.trial_ends_at = start, end, None
            if sub.status == Subscription.Status.TRIALING:
                sub.status = Subscription.Status.ACTIVE
            sub.save()
        overdue = BillingInvoice.objects.filter(subscription=sub, status=BillingInvoice.Status.SENT, due_on__lt=today).order_by("due_on").first()
        if overdue and sub.status in (Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE):
            if sub.status == Subscription.Status.ACTIVE:
                sub.status = Subscription.Status.PAST_DUE
                sub.save(update_fields=["status", "updated_at"])
                chased += 1
            if today > overdue.due_on + timedelta(days=grace_days()):
                sub.status = Subscription.Status.SUSPENDED
                sub.save(update_fields=["status", "updated_at"])
                Tenant.objects.filter(pk=sub.tenant_id, status=Tenant.Status.ACTIVE).update(status=Tenant.Status.SUSPENDED)
                suspended += 1
    return {"invoiced": made, "past_due": chased, "suspended": suspended}


def run_cycle_task():
    return run_cycle()
