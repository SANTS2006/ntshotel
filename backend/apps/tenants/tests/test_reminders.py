from datetime import timedelta

import pytest
from django.utils import timezone

from apps.tenants import billing
from apps.tenants.models import Plan, SubscriptionEvent

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def test_reminders_are_sent_once_and_future_prices_apply_on_their_date(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    plan = Plan.objects.create(name="P", code="p", price=100, trial_days=14, max_branches=1)
    sub = billing.assign_plan(palm, plan)
    today = timezone.localdate()
    sub.trial_ends_at = today + timedelta(days=2)
    sub.save()
    assert billing.run_cycle(today)["reminders"] >= 1
    assert billing.run_cycle(today)["reminders"] == 0  # not told twice
    assert SubscriptionEvent.objects.filter(tenant=palm, kind="trial_ending").count() == 1
    later = today + timedelta(days=5)
    r = as_user(admin).post(f"/api/v1/platform/plans/{plan.pk}/change-price/", {"price": "150.00", "reason": "Rise", "effective_date": str(later)}, format="json")
    assert r.status_code == 200 and r.data["price"] == "100.00"  # not yet
    billing.run_cycle(later)
    plan.refresh_from_db()
    assert plan.price == 150
