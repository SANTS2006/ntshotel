"""Plans, subscriptions and the invoices hotels pay the platform. Plan limits and features are enforced here.

A hotel with no subscription is not limited (hotels that joined before plans existed keep working until the
platform admin assigns one). Nothing is charged automatically: invoices are raised and sent, and the platform
admin records the payment once the money has arrived by whatever route they agreed with the hotel.
"""
import calendar
import logging
import uuid
from datetime import date, timedelta
from decimal import Decimal
from html import escape

from django.conf import settings
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.notifications.email import platform_branded, send_email

from apps.audit_logs.service import log_action

from .models import (FEATURES, BillingInvoice, BillingPayment, Plan, PlanPriceChange, Subscription, SubscriptionEvent, Tenant,
                     TrialClaim)

log = logging.getLogger(__name__)
DUE_DAYS = 7
MONTHS = {Plan.Interval.MONTHLY: 1, Plan.Interval.QUARTERLY: 3, Plan.Interval.YEARLY: 12}
# the code folder of a view tells which feature of the plan it belongs to
FEATURE_OF_APP = {name: name for name in FEATURES}
LABELS = {"rooms": "rooms", "branches": "branches", "staff": "staff accounts", "storage_mb": "MB of pictures"}
COUNTED = ("rooms", "branches", "staff", "storage_mb")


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
    from apps.rooms.models import RoomImage
    from .models import HotelPhoto
    used = (RoomImage.objects.filter(tenant=tenant).aggregate(s=Sum("size_bytes"))["s"] or 0) + (HotelPhoto.objects.filter(tenant=tenant).aggregate(s=Sum("size_bytes"))["s"] or 0)
    from .models import StoredFile
    used += StoredFile.objects.filter(tenant=tenant).aggregate(s=Sum("size_bytes"))["s"] or 0
    return {"storage_mb": -(-used // (1024 * 1024)),
            "rooms": Room.objects.filter(tenant=tenant).count(),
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
    if kind != "storage_mb" and cap is not None and usage(tenant)[kind] >= cap:
        raise ValidationError({"detail": f"Your {plan.name} plan allows {cap} {LABELS[kind]}. "
                                         "Ask the platform to move you to a bigger plan to add more."})


def check_storage(tenant, new_bytes):
    """Refuse a picture that would take the hotel past the storage its plan allows."""
    plan = plan_of(tenant)
    cap = limit_of(plan, "storage_mb")
    if cap is None:
        return
    if (usage(tenant)["storage_mb"] * 1024 * 1024) + new_bytes > cap * 1024 * 1024:
        raise ValidationError({"detail": f"Your {plan.name} plan allows {cap} MB of pictures. Delete some pictures or move to a bigger plan to add more."})


def feature_blocked(user, view):
    """The message to show when the view belongs to a feature the hotel's plan does not include, else None."""
    if user.is_platform_admin or not user.tenant_id:
        return None
    if not user.tenant.is_operational:
        return "This hotel is unavailable."
    sub = getattr(user.tenant, "subscription", None)
    if sub and sub.locked and not getattr(view, "billing_portal", False):
        return "This hotel's service is paused until its subscription is paid. Your administrator can pay on the billing page."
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
        if not _other_overdue(sub, exclude=inv):
            sub.status = Subscription.Status.ACTIVE
            sub.save(update_fields=["status", "updated_at"])
    if sub and inv.upgrade_to_id:
        apply_plan_change(sub, inv.upgrade_to, kind="upgraded")
        inv.upgrade_to = None
        inv.save(update_fields=["upgrade_to", "updated_at"])
    if sub and sub.status == Subscription.Status.EXPIRED:
        sub.status = Subscription.Status.ACTIVE
        sub.save(update_fields=["status", "updated_at"])
    _tell(inv.tenant, f"Payment received for {inv.number}", f"<p>Thank you. We have received your payment of {inv.currency} {inv.amount:,.2f}. Your plan is active.</p>")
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
def _tell(tenant, title, body):
    """Email the hotel's contact address. A mail failure never blocks billing."""
    try:
        if tenant.contact_email:
            send_email(tenant.contact_email, f"{title} - {settings.PLATFORM_NAME}", platform_branded(title, f"<p>Hello {escape(tenant.name)},</p>{body}"))
    except Exception:  # noqa: BLE001
        log.warning("Could not email %s about %s", tenant.slug, title)


def record(tenant, kind, *, from_plan="", to_plan="", note="", by=None):
    return SubscriptionEvent.objects.create(tenant=tenant, kind=kind, from_plan=from_plan, to_plan=to_plan, note=note[:300], by=by)


def trial_eligible(*emails):
    return not TrialClaim.objects.filter(email__in=[e.lower() for e in emails if e]).exists()


def sellable(plan):
    if not plan.is_active or plan.archived_at:
        raise ValidationError({"plan": "This plan is not available to new hotels."})


@transaction.atomic
def annual_price_changed(plan, old):
    """Hotels paying yearly are told, and move to the new annual price at their next renewal."""
    for sub in subscribers(plan).filter(price_override__isnull=True, billing_interval="yearly"):
        sub.pending_price, sub.pending_from = plan.annual_price, sub.period_end
        sub.save(update_fields=["pending_price", "pending_from", "updated_at"])
        _tell(sub.tenant, f"The yearly price of your {plan.name} plan is changing",
              f"<p>At your next renewal on <b>{sub.period_end}</b> the yearly price will be <b>{plan.currency} {plan.annual_price:,.2f}</b> (it was {plan.currency} {sub.price:,.2f}).</p>")
        record(sub.tenant, "price_notice", to_plan=plan.name, note=f"{sub.price} to {plan.annual_price} from {sub.period_end}")


def set_cycle(sub, cycle, *, user=None):
    """Pay a monthly plan once a year at its annual price, or go back to monthly. It starts with the next invoice."""
    if cycle not in ("monthly", "yearly"):
        raise ValidationError({"cycle": "Choose monthly or yearly."})
    if sub.plan.interval != "monthly" or sub.plan.annual_price is None:
        raise ValidationError({"cycle": "This plan has no separate annual price."})
    if sub.price_override is not None:
        raise ValidationError({"cycle": "Your price was agreed with the platform, so it has to change the billing cycle."})
    sub.billing_interval = "yearly" if cycle == "yearly" else ""
    sub.agreed_price = sub.plan.price_for(sub.billing_interval)
    sub.pending_price = sub.pending_from = None
    sub.save()
    record(sub.tenant, "cycle_changed", to_plan=sub.plan.name, note=cycle, by=user)
    log_action("subscription.cycle_changed", user=user, tenant=sub.tenant, resource=sub, new={"cycle": cycle})
    return sub


def assign_plan(tenant, plan, *, price_override=None, start=None, notes="", user=None, admin_email=""):
    """Put a hotel on a plan, or move it. A new subscription starts a free trial (once per email address)."""
    start = start or timezone.localdate()
    sub = Subscription.objects.filter(tenant=tenant).first()
    if sub:
        if plan.pk != sub.plan_id:
            sellable(plan)
            record(tenant, "plan_changed", from_plan=sub.plan.name, to_plan=plan.name, by=user)
            sub.agreed_price, sub.billing_interval = plan.price, ""
        sub.plan, sub.price_override, sub.notes = plan, price_override, notes or sub.notes
        sub.save()
        return sub
    sellable(plan)
    days = plan.trial_days if trial_eligible(tenant.contact_email, admin_email) else 0
    trial_end = start + timedelta(days=days) if days else None
    sub = Subscription.objects.create(
        tenant=tenant, plan=plan, status=Subscription.Status.TRIALING if trial_end else Subscription.Status.ACTIVE,
        period_start=start, period_end=trial_end or start, trial_ends_at=trial_end, price_override=price_override,
        agreed_price=plan.price, notes=notes)
    if trial_end:
        for mail in {tenant.contact_email.lower(), admin_email.lower()} - {""}:
            TrialClaim.objects.get_or_create(email=mail, defaults={"tenant": tenant})
        _tell(tenant, "Your free trial has started", f"<p>Your {days}-day free trial of the <b>{escape(plan.name)}</b> plan runs until <b>{trial_end}</b>.</p>")
    record(tenant, "subscribed", to_plan=plan.name, note=f"trial until {trial_end}" if trial_end else "", by=user)
    return sub


# --- plan prices and retirement ---------------------------------------------------------------------------
def subscribers(plan):
    return Subscription.objects.filter(plan=plan).exclude(status=Subscription.Status.CANCELLED).select_related("tenant", "plan")


def impact(plan):
    """What deleting or retiring a plan would touch."""
    return {"subscribers": subscribers(plan).count(), "all_subscriptions": plan.subscriptions.count(),
            "invoices": BillingInvoice.objects.filter(subscription__plan=plan).count(), "can_delete": not plan.subscriptions.exists()}


@transaction.atomic
def change_price(plan, *, price, reason, user, currency=None, effective=None, apply_to_existing=False, confirm=False):
    """Set a plan's price, keeping the old one on record. Hotels already on the plan keep their agreed price unless
    `apply_to_existing`, and then only from the effective date and after being told."""
    price, currency, effective = Decimal(price), currency or plan.currency, effective or timezone.localdate()
    if price < 0:
        raise ValidationError({"price": "A price cannot be negative."})
    if currency != plan.currency and subscribers(plan).exists():
        raise ValidationError({"currency": "Hotels are on this plan. Create a new plan to charge in another currency."})
    if not reason.strip():
        raise ValidationError({"reason": "Say why the price is changing."})
    if apply_to_existing and subscribers(plan).exists() and not confirm:
        raise ValidationError({"confirm": f"{subscribers(plan).count()} hotel(s) are on this plan. Confirm to tell them of the new price."})
    change = PlanPriceChange.objects.create(
        plan=plan, old_price=plan.price, new_price=price, old_currency=plan.currency, new_currency=currency, interval=plan.interval,
        effective_date=effective, apply_to_existing=apply_to_existing, reason=reason[:300], changed_by=user)
    log_action("plan.price_changed", user=user, resource=plan, previous={"price": str(plan.price), "currency": plan.currency},
               new={"price": str(price), "currency": currency, "effective": str(effective), "existing": apply_to_existing, "reason": reason[:300]})
    if effective <= timezone.localdate():
        apply_price_change(change)
    return change


def apply_price_change(change):
    plan = change.plan
    plan.price, plan.currency = change.new_price, change.new_currency
    plan.save(update_fields=["price", "currency", "updated_at"])
    change.applied = True
    change.save(update_fields=["applied", "updated_at"])
    if change.apply_to_existing:
        for sub in subscribers(plan).filter(price_override__isnull=True, billing_interval=""):  # yearly payers keep the annual price they chose
            sub.pending_price, sub.pending_from = change.new_price, change.effective_date
            sub.save(update_fields=["pending_price", "pending_from", "updated_at"])
            _tell(sub.tenant, f"The price of your {plan.name} plan is changing",
                  f"<p>Your price is now {plan.currency} {sub.price:,.2f} per {plan.interval} period. From <b>{change.effective_date}</b>, "
                  f"at your next renewal, it will be <b>{plan.currency} {change.new_price:,.2f}</b>.</p><p>Reason: {escape(change.reason)}</p>")
            record(sub.tenant, "price_notice", to_plan=plan.name, note=f"{sub.price} to {change.new_price} from {change.effective_date}")


def retire(plan, *, archive, user):
    if archive:
        for sub in subscribers(plan):
            _tell(sub.tenant, f"The {plan.name} plan is being retired",
                  "<p>It is no longer offered to new hotels. Your subscription and price continue as they are. The platform may offer you a move to another plan.</p>")
    plan.is_active = False
    plan.archived_at = timezone.now() if archive else None
    plan.save(update_fields=["is_active", "archived_at", "updated_at"])
    log_action("plan.archived" if archive else "plan.deactivated", user=user, resource=plan)


def migration_preview(old, new):
    """Per hotel: old and new price, what blocks the move, and the features it would lose."""
    rows = []
    for sub in subscribers(old):
        used = usage(sub.tenant)
        blockers = [f"{used[k]} {LABELS[k]} in use, {getattr(new, f'max_{k}')} allowed" for k in COUNTED
                    if getattr(new, f"max_{k}") is not None and used[k] > getattr(new, f"max_{k}")]
        rows.append({"tenant": str(sub.tenant_id), "hotel": sub.tenant.name, "status": sub.status, "old_price": str(sub.price), "new_price": str(new.price),
                     "currency": new.currency, "blockers": blockers, "features_lost": sorted(set(old.features or []) - set(new.features or []))})
    return rows


@transaction.atomic
def migrate_plan(old, new, *, user):
    """Move every hotel that fits onto the new plan. Hotels over the new limits stay put and are reported; nothing
    is ever removed from them."""
    if old.pk == new.pk:
        raise ValidationError({"to_plan": "Choose a different plan."})
    sellable(new)
    moved, skipped = 0, []
    for row in migration_preview(old, new):
        if row["blockers"]:
            skipped.append(row)
            continue
        sub = Subscription.objects.select_for_update().get(tenant_id=row["tenant"])
        sub.plan, sub.agreed_price, sub.pending_price, sub.pending_from = new, new.price if sub.price_override is None else sub.agreed_price, None, None
        sub.save()
        record(sub.tenant, "plan_migrated", from_plan=old.name, to_plan=new.name, by=user)
        _tell(sub.tenant, "Your plan has changed", f"<p>The <b>{escape(old.name)}</b> plan is being retired. You have been moved to <b>{escape(new.name)}</b>.</p>")
        moved += 1
    log_action("plan.migrated", user=user, resource=old, new={"to": new.code, "moved": moved, "skipped": len(skipped)})
    return {"moved": moved, "skipped": skipped}


# --- paying an invoice online -------------------------------------------------------------------------------
def start_payment(inv, *, return_url):
    """A Monime checkout session in the platform's own account. The hotel's own financial account is never used."""
    from apps.payments import monime
    if inv.status not in (BillingInvoice.Status.SENT, BillingInvoice.Status.DRAFT):
        raise ValidationError({"detail": f"This invoice is {inv.status}."})
    if not monime.is_configured():
        raise ValidationError({"detail": "Online payment is not set up yet. Contact the platform."})
    bp = BillingPayment.objects.create(invoice=inv, tenant=inv.tenant, reference=f"SUB-{uuid.uuid4().hex[:24]}", amount=inv.amount, currency=inv.currency)
    try:
        session = monime.create_checkout_session(payment=bp, title=f"{settings.PLATFORM_NAME} invoice {inv.number}", success_url=return_url,
                                                 cancel_url=return_url, financial_account_id=settings.PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID or None)
    except monime.MonimeError as exc:
        bp.status = BillingPayment.Status.FAILED
        bp.save(update_fields=["status", "updated_at"])
        raise ValidationError({"detail": "The payment provider could not start the payment. Try again."}) from exc
    result = session.get("result", session)
    bp.provider_session_id = str(result.get("id", ""))[:100]
    bp.checkout_url = str(result.get("redirectUrl", ""))[:500]
    bp.save(update_fields=["provider_session_id", "checkout_url", "updated_at"])
    return bp


def sync_payment(bp):
    """Ask Monime for the truth and apply it once. Safe from the webhook, the return page and reconciliation."""
    from apps.payments import monime
    if not bp.provider_session_id or bp.status != BillingPayment.Status.PENDING:
        return bp
    session = monime.get_checkout_session(bp.provider_session_id)
    session = session.get("result", session)
    status = session.get("status")
    with transaction.atomic():
        bp = BillingPayment.objects.select_for_update().select_related("invoice").get(pk=bp.pk)
        if bp.status != BillingPayment.Status.PENDING:
            return bp
        if status == "completed":
            if session.get("reference") != bp.reference or monime.session_total_minor(session) != (bp.currency, monime.to_minor(bp.amount)):
                log_action("billing.payment_mismatch", tenant=bp.tenant, resource=bp)
                return bp  # never accept a payment that does not match what was asked for
            bp.status = BillingPayment.Status.SUCCEEDED
            bp.save(update_fields=["status", "updated_at"])
            if bp.invoice.status not in (BillingInvoice.Status.PAID, BillingInvoice.Status.VOID):
                mark_paid(bp.invoice, method="monime", reference=bp.reference)
        elif status in ("cancelled", "expired"):
            bp.status = BillingPayment.Status.FAILED
            bp.save(update_fields=["status", "updated_at"])
    return bp


def reconcile_payments():
    from . import platform_withdrawals
    from .models import PlatformWithdrawal
    for w in PlatformWithdrawal.objects.filter(status__in=PlatformWithdrawal.OPEN):
        try:
            platform_withdrawals.sync(w)
        except Exception:  # noqa: BLE001
            log.warning("Could not check platform withdrawal %s", w.number)
    since = timezone.now() - timedelta(days=3)
    for bp in BillingPayment.objects.filter(status="pending", created_at__gte=since).exclude(provider_session_id=""):
        try:
            sync_payment(bp)
        except Exception:  # noqa: BLE001
            log.warning("Could not check subscription payment %s", bp.reference)


def apply_plan_change(sub, plan, *, kind):
    old = sub.plan
    if sub.billing_interval and not (plan.interval == "monthly" and plan.annual_price is not None):
        sub.billing_interval = ""  # the new plan has no annual price, so it goes back to its own interval
    sub.plan, sub.agreed_price, sub.next_plan, sub.pending_price, sub.pending_from = plan, plan.price_for(sub.billing_interval), None, None, None
    sub.save()
    record(sub.tenant, kind, from_plan=old.name, to_plan=plan.name)
    log_action(f"subscription.{kind}", tenant=sub.tenant, resource=sub, previous={"plan": old.code}, new={"plan": plan.code})


def monthly(plan, price=None):
    return (plan.price if price is None else price) / MONTHS[plan.interval]


def plan_change_quote(sub, plan, today=None):
    """What switching to `plan` would do now: upgrade (pay the difference for the days left) or downgrade (at renewal)."""
    today = today or timezone.localdate()
    if plan.pk == sub.plan_id:
        raise ValidationError({"plan": "You are already on this plan."})
    sellable(plan)
    same_terms = plan.currency == sub.plan.currency and plan.interval == sub.plan.interval and not sub.billing_interval
    now_price = sub.price
    up = same_terms and plan.price > sub.price  # prices in another currency or interval cannot be prorated: those switch at renewal
    quote = {"direction": "upgrade" if up else "downgrade" if same_terms else "at_renewal", "currency": plan.currency, "new_price": plan.price, "current_price": now_price}
    if up:
        total = max((sub.period_end - sub.period_start).days, 1)
        left = 0 if sub.status == Subscription.Status.TRIALING else max((sub.period_end - today).days, 0)
        quote.update(days_left=left, period_days=total, amount=((plan.price - now_price) * left / total).quantize(Decimal("0.01")))
    else:
        used, over = usage(sub.tenant), []
        for k in COUNTED:
            cap = getattr(plan, f"max_{k}")
            if cap is not None and used[k] > cap:
                over.append(f"{used[k]} {LABELS[k]} in use, {cap} allowed")
        quote.update(blockers=over, takes_effect=str(sub.period_end), features_lost=sorted(set(sub.plan.features or []) - set(plan.features or [])))
    return quote


@transaction.atomic
def change_plan(sub, plan, *, user=None):
    """Upgrade: an invoice for the prorated difference, and the new plan starts once it is paid. Downgrade: checked against
    what the hotel uses today, then started at renewal. Nothing is ever deleted."""
    quote = plan_change_quote(sub, plan)
    if quote["direction"] != "upgrade":
        if quote["blockers"]:
            raise ValidationError({"plan": "You cannot move down yet: " + "; ".join(quote["blockers"]) + ". Reduce them first; nothing is deleted for you."})
        sub.next_plan = plan
        sub.save(update_fields=["next_plan", "updated_at"])
        record(sub.tenant, "downgrade_scheduled", from_plan=sub.plan.name, to_plan=plan.name, note=f"from {sub.period_end}", by=user)
        return {**quote, "invoice": None}
    if quote["amount"] <= 0:  # a trial, or the last day: nothing to pay, so it starts now
        apply_plan_change(sub, plan, kind="upgraded")
        return {**quote, "invoice": None}
    inv = raise_invoice(tenant=sub.tenant, subscription=sub, amount=quote["amount"], description=f"Upgrade to {plan.name} for the rest of this period",
                        period=(timezone.localdate(), sub.period_end))
    inv.upgrade_to, inv.status = plan, BillingInvoice.Status.SENT
    inv.save(update_fields=["upgrade_to", "status", "updated_at"])
    record(sub.tenant, "upgrade_invoiced", from_plan=sub.plan.name, to_plan=plan.name, by=user)
    return {**quote, "invoice": str(inv.pk)}


def _once(tenant, kind, note):
    """True the first time this notice is due, so a job that runs every few hours tells a hotel only once."""
    if SubscriptionEvent.objects.filter(tenant=tenant, kind=kind, note=note).exists():
        return False
    record(tenant, kind, note=note)
    return True


def send_reminders(today):
    """Trial ending, renewal coming, plan limits nearly reached. Each is sent once."""
    S, sent = Subscription.Status, 0
    for sub in Subscription.objects.select_related("plan", "tenant").exclude(status__in=[S.CANCELLED, S.SUSPENDED, S.EXPIRED]):
        t = sub.tenant
        if sub.status == S.TRIALING and sub.trial_ends_at and 0 <= (sub.trial_ends_at - today).days <= 3 and _once(t, "trial_ending", str(sub.trial_ends_at)):
            _tell(t, "Your free trial ends soon", f"<p>Your trial ends on <b>{sub.trial_ends_at}</b>. After that your first invoice is due and the system pauses until it is paid.</p>")
            sent += 1
        if sub.status == S.ACTIVE and not sub.cancel_at_period_end and sub.price > 0 and 0 <= (sub.period_end - today).days <= 7 and _once(t, "renewal_upcoming", str(sub.period_end)):
            _tell(t, "Your plan renews soon", f"<p>Your <b>{escape(sub.plan.name)}</b> plan renews on <b>{sub.period_end}</b>. An invoice will be sent then.</p>")
            sent += 1
        used = usage(t)
        for kind in COUNTED:
            cap = getattr(sub.plan, f"max_{kind}")
            if cap and used[kind] / cap >= 0.9 and _once(t, "limit_warning", f"{kind}:{sub.plan_id}:{cap}"):
                _tell(t, "You are near your plan limit", f"<p>You are using {used[kind]} of the {cap} {LABELS[kind]} your {escape(sub.plan.name)} plan allows. Upgrade from the billing page to add more.</p>")
                sent += 1
    return sent


def run_cycle(today=None):
    """Raise and send the invoice for each subscription whose paid period has ended; lock those that stay unpaid.
    Safe to run as often as you like."""
    today = today or timezone.localdate()
    made = chased = suspended = 0
    for change in PlanPriceChange.objects.filter(applied=False, effective_date__lte=today).select_related("plan"):
        apply_price_change(change)  # a price set for a future date takes effect on it
    reminders = send_reminders(today)
    S = Subscription.Status
    for sub in Subscription.objects.select_related("plan", "tenant").exclude(status=S.CANCELLED):
        if sub.period_end <= today and sub.status != S.EXPIRED:
            if sub.cancel_at_period_end:
                sub.status = S.CANCELLED
                sub.save(update_fields=["status", "updated_at"])
                continue
            if sub.next_plan_id:  # a downgrade starts with the new period
                apply_plan_change(sub, sub.next_plan, kind="downgraded")
            start = sub.period_end
            end = add_months(start, MONTHS[sub.cycle])
            if sub.pending_price is not None and sub.pending_from and sub.pending_from <= start:
                sub.agreed_price, sub.pending_price, sub.pending_from = sub.pending_price, None, None
            if sub.price > 0 and not BillingInvoice.objects.filter(subscription=sub, period_start=start).exists():
                inv = raise_invoice(tenant=sub.tenant, subscription=sub, amount=sub.price, period=(start, end), due_on=today if sub.status == S.TRIALING else None,
                                    description=f"{sub.plan.name} plan, {start} to {end}")
                try:
                    send_invoice(inv)
                except Exception:  # noqa: BLE001 - no contact email, or the mail provider is down: the draft stays to resend
                    log.warning("Invoice %s was raised but not emailed", inv.number)
                made += 1
            if sub.status == S.TRIALING and sub.price > 0:
                sub.status = S.EXPIRED  # the trial is over: nothing opens until the first invoice is paid
                _tell(sub.tenant, "Your free trial has ended", "<p>Your trial has ended. Pay your first invoice from the billing page to keep using the system.</p>")
                suspended += 1
            sub.period_start, sub.period_end, sub.trial_ends_at = start, end, None
            if sub.status == S.TRIALING:
                sub.status = S.ACTIVE
            sub.save()
        overdue = BillingInvoice.objects.filter(subscription=sub, status=BillingInvoice.Status.SENT, due_on__lt=today).order_by("due_on").first()
        if overdue and sub.status in (S.ACTIVE, S.PAST_DUE):
            if sub.status == S.ACTIVE:
                sub.status = S.PAST_DUE
                sub.save(update_fields=["status", "updated_at"])
                chased += 1
                _tell(sub.tenant, f"Invoice {overdue.number} is overdue", "<p>Please pay from the billing page to avoid your service being paused.</p>")
            if today > overdue.due_on + timedelta(days=grace_days()):
                sub.status = S.SUSPENDED
                sub.save(update_fields=["status", "updated_at"])
                _tell(sub.tenant, "Your service is paused", f"<p>Invoice {overdue.number} is unpaid. Only your administrator can sign in, to pay on the billing page.</p>")
                suspended += 1
    return {"invoiced": made, "past_due": chased, "suspended": suspended, "reminders": reminders}


def run_cycle_task():
    reconcile_payments()
    return run_cycle()
