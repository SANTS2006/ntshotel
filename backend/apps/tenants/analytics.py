"""The platform's own figures: hotels, subscriptions and the platform's subscription revenue. All from stored records.

The hotels' own business (their bookings and guest payments) is shown apart and labelled, and is never added into
the platform's revenue.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.core.permissions import IsPlatformAdmin, PasswordChangeNotPending

from . import billing
from .models import Branch, BillingInvoice, BillingPayment, Plan, Subscription, SubscriptionEvent, Tenant, TrialClaim

PER_MONTH = {"monthly": 1, "quarterly": 3, "yearly": 12}


def window(params):
    today = timezone.localdate()
    key = params.get("range", "30d")
    try:
        if key == "custom":
            start, end = date.fromisoformat(params["from"]), date.fromisoformat(params["to"])
            if start > end:
                start, end = end, start
            return start, min(end, today), key
    except (KeyError, ValueError):
        key = "30d"
    days = {"today": 0, "7d": 6, "30d": 29, "90d": 89}.get(key)
    return (today.replace(month=1, day=1) if key == "year" else today - timedelta(days=days if days is not None else 29)), today, key


def series(qs, field, start, end, value=None):
    """One point per day, empty days as zero."""
    rows = qs.filter(**{f"{field}__date__gte": start, f"{field}__date__lte": end}).annotate(d=TruncDate(field)).values("d")
    rows = rows.annotate(v=Sum(value) if value else Count("id")).order_by("d")
    got = {r["d"]: float(r["v"] or 0) for r in rows}
    return [{"date": str(start + timedelta(days=i)), "value": got.get(start + timedelta(days=i), 0)} for i in range((end - start).days + 1)]


class AnalyticsView(APIView):
    permission_classes = [IsAuthenticated, PasswordChangeNotPending, IsPlatformAdmin]

    @extend_schema(responses={200: dict})
    def get(self, request):
        start, end, key = window(request.query_params)
        S, hotels = Subscription.Status, Tenant.objects
        subs = Subscription.objects.select_related("plan", "tenant")
        live = [s for s in subs.filter(status__in=[S.ACTIVE, S.PAST_DUE]) if s.price > 0]
        mrr = sum((s.price / PER_MONTH[s.plan.interval] for s in live), Decimal(0))
        paid = BillingInvoice.objects.filter(status="paid")
        in_range = paid.filter(paid_at__date__gte=start, paid_at__date__lte=end)
        money = lambda qs: str(qs.aggregate(t=Sum("amount"))["t"] or 0)  # noqa: E731
        pays = BillingPayment.objects.filter(created_at__date__gte=start, created_at__date__lte=end)
        count = {p["status"]: p["n"] for p in pays.values("status").annotate(n=Count("id"))}
        settled = count.get("succeeded", 0) + count.get("failed", 0)
        claims = TrialClaim.objects.values("tenant").distinct().count()
        converted = paid.filter(subscription__isnull=False).values("tenant").distinct().count()
        by_plan = []
        for plan in Plan.objects.all():
            plan_subs = subs.filter(plan=plan)
            by_plan.append({"plan": plan.name, "subscribers": plan_subs.exclude(status=S.CANCELLED).count(), "active": plan_subs.filter(status=S.ACTIVE).count(),
                            "trialing": plan_subs.filter(status=S.TRIALING).count(), "cancelled": plan_subs.filter(status=S.CANCELLED).count(),
                            "revenue": money(in_range.filter(subscription__plan=plan))})
        events = SubscriptionEvent.objects.filter(created_at__date__gte=start, created_at__date__lte=end)
        near, renewals, overdue = [], [], []
        for s in subs.exclude(status=S.CANCELLED):
            used = billing.usage(s.tenant)
            for kind in ("rooms", "branches", "staff"):
                cap = getattr(s.plan, f"max_{kind}")
                if cap and used[kind] / cap >= 0.8:
                    near.append({"hotel": s.tenant.name, "limit": kind, "used": used[kind], "allowed": cap})
            if s.status in (S.ACTIVE, S.TRIALING) and today_plus(14) >= s.period_end:
                renewals.append({"hotel": s.tenant.name, "plan": s.plan.name, "date": s.period_end, "status": s.status})
            if s.status in (S.PAST_DUE, S.SUSPENDED, S.EXPIRED):
                overdue.append({"hotel": s.tenant.name, "plan": s.plan.name, "status": s.status})
        from apps.payments.models import Payment
        from apps.reservations.models import Guest, Reservation
        from apps.rooms.models import Room
        return Response({
            "range": {"key": key, "from": start, "to": end},
            "kpis": {
                "hotels": hotels.exclude(status="deleted").count(), "active_hotels": hotels.filter(status="active").count(),
                "suspended_hotels": hotels.filter(status="suspended").count(), "deleted_hotels": hotels.filter(status="deleted").count(),
                "on_trial": subs.filter(status=S.TRIALING).count(), "active_subscriptions": subs.filter(status=S.ACTIVE).count(),
                "past_due": subs.filter(status=S.PAST_DUE).count(), "expired": subs.filter(status=S.EXPIRED).count(),
                "users": User.objects.filter(tenant__isnull=False).count(), "branches": Branch.objects.count(),
                "revenue_total": money(paid), "revenue_in_range": money(in_range), "mrr": str(mrr.quantize(Decimal("0.01"))), "arr": str((mrr * 12).quantize(Decimal("0.01"))),
                "payments_succeeded": count.get("succeeded", 0), "payments_failed": count.get("failed", 0), "payments_pending": count.get("pending", 0),
                "payment_success_rate": round(100 * count.get("succeeded", 0) / settled, 1) if settled else None,
                "trial_conversion_rate": round(100 * converted / claims, 1) if claims else None,
                "upgrades_or_changes": events.filter(kind__in=["plan_changed", "plan_migrated"]).count(),
                "cancellations": subs.filter(status=S.CANCELLED).count(),
            },
            "by_plan": by_plan,
            "revenue_series": series(paid, "paid_at", start, end, "amount"),
            "growth_series": series(Subscription.objects.all(), "created_at", start, end),
            "recent_hotels": list(Tenant.objects.exclude(status="deleted").order_by("-created_at").values("name", "city", "status", "created_at")[:6]),
            "near_limits": near[:10], "renewals": sorted(renewals, key=lambda r: r["date"])[:10], "overdue": overdue[:10],
            # the hotels' own business, apart from the platform's money
            "hotels_business": {"bookings": Reservation.objects.count(), "guests": Guest.objects.count(), "rooms": Room.objects.count(),
                                "guest_payments_received": str(Payment.objects.filter(status="completed").aggregate(t=Sum("amount"))["t"] or 0),
                                "note": "Money the hotels took from their own guests. It belongs to them and is not platform revenue."},
        })


def today_plus(days):
    return timezone.localdate() + timedelta(days=days)
