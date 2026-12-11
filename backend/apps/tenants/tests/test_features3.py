from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from apps.core.phone import normalise
from apps.tenants import billing
from apps.tenants.models import HotelPhoto, Plan, Tenant

from .test_messages import as_user, two_hotels  # noqa: F401

pytestmark = pytest.mark.django_db


def test_phone_numbers_are_stored_in_one_shape():
    assert normalise("+232 76-123 456") == "+23276123456" and normalise("00232 (76) 123456") == "+23276123456" and normalise("") == ""
    for bad in ("076123456", "+0123456", "abc", "+23"):
        with pytest.raises(ValueError):
            normalise(bad)


def test_plan_subscribers_and_annual_price_cycle(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    plan = Plan.objects.create(name="P", code="p", price=100, annual_price=1000, trial_days=0)
    sub = billing.assign_plan(palm, plan)
    rows = as_user(admin).get(f"/api/v1/platform/plans/{plan.pk}/subscribers/").data["hotels"]
    assert [r["slug"] for r in rows] == ["palm"] and rows[0]["price"] == "100.00"
    c = as_user(owner)
    assert c.post("/api/v1/hotel/billing/cycle/", {"cycle": "yearly"}, format="json").data["price"] == "1000.00"
    sub.refresh_from_db()
    sub.period_end = timezone.localdate()
    sub.save()
    billing.run_cycle()
    inv = sub.invoices.get(period_start=sub.period_end)
    assert inv.amount == Decimal("1000.00") and (inv.period_end - inv.period_start).days >= 365
    bad = Plan.objects.create(name="Q", code="q", price=5, trial_days=0)
    assert as_user(admin).patch(f"/api/v1/platform/plans/{bad.pk}/", {"annual_price": "-1"}, format="json").status_code == 400


def test_picture_storage_is_limited_by_the_plan(two_hotels):
    palm, owner, *_ = two_hotels
    plan = Plan.objects.create(name="S", code="s", price=1, trial_days=0, max_storage_mb=1)
    billing.assign_plan(palm, plan)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 10
    photo = lambda: HotelPhoto(tenant=palm, image=SimpleUploadedFile("a.png", png))  # noqa: E731
    p = photo()
    p.save()
    assert HotelPhoto.objects.get(pk=p.pk).size_bytes == len(png)
    big = HotelPhoto(tenant=palm, image=SimpleUploadedFile("b.png", b"0" * (1024 * 1024 + 1)))
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        big.save()


def test_permanent_erase_needs_super_password_slug_and_time(two_hotels):
    palm, owner, reef, reef_owner, admin = two_hotels
    c = as_user(admin)
    c.post(f"/api/v1/tenants/{palm.pk}/delete/", {"reason": "Closed"}, format="json")
    url = f"/api/v1/platform/deleted-hotels/{palm.pk}/purge/"
    body = {"reason": "Requested", "password": "wrong", "confirm_slug": "palm"}
    assert c.post(url, body, format="json").status_code == 400  # wrong password
    admin.set_password("Correct-horse-9!")
    admin.save()
    ok = {**body, "password": "Correct-horse-9!"}
    assert c.post(url, ok, format="json").status_code == 400  # too soon
    Tenant.objects.filter(pk=palm.pk).update(deleted_at=timezone.now() - timedelta(days=31))
    assert c.post(url, {**ok, "confirm_slug": "nope"}, format="json").status_code == 400
    assert as_user(owner).post(url, ok, format="json").status_code in (403, 404)
    assert c.post(url, ok, format="json").data["erased"] is True
    palm.refresh_from_db()
    owner.refresh_from_db()
    assert palm.purged_at and owner.email.startswith("erased-") and not owner.is_active
    assert c.post(f"/api/v1/platform/deleted-hotels/{palm.pk}/restore/", {}, format="json").status_code == 400


def test_other_pictures_count_and_yearly_payers_hear_of_annual_price_changes(two_hotels):
    from apps.tenants.models import StoredFile
    palm, owner, reef, reef_owner, admin = two_hotels
    plan = Plan.objects.create(name="Y", code="y", price=100, annual_price=1000, trial_days=0, max_storage_mb=1)
    sub = billing.assign_plan(palm, plan)
    billing.set_cycle(sub, "yearly")
    owner.avatar = SimpleUploadedFile("me.png", b"\x89PNG\r\n\x1a\n" + b"0" * 600_000)
    owner.save()
    assert StoredFile.objects.filter(tenant=palm).count() == 1 and billing.usage(palm)["storage_mb"] == 1
    owner.avatar = SimpleUploadedFile("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * 600_000)
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        owner.save()
    r = as_user(admin).patch(f"/api/v1/platform/plans/{plan.pk}/", {"annual_price": "1200"}, format="json")
    assert r.status_code == 200, r.data
    sub.refresh_from_db()
    assert sub.pending_price == 1200 and sub.price == 1000
