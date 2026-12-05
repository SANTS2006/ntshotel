"""One hotel's lost records come back; nothing that still exists, and no other hotel, is touched."""
import io
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command

from apps.audit_logs.models import AuditLog
from apps.backups.hotel import restore_hotel
from apps.backups.services import BackupError
from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.payments import services as pay
from apps.payments.models import Invoice, InvoiceCounter, Payment, Receipt
from apps.reports.tests.test_phase10 import _c, backup_env, book, hotel, make_backup  # noqa: F401  (fixtures)
from apps.rooms.models import Amenity, Room

pytestmark = pytest.mark.django_db


def lose(queryset):
    """Delete behind the application's back, as a bad script or a mistake in the database console would."""
    queryset._raw_delete(queryset.db)


@pytest.fixture
def saved(backup_env):
    a, b = hotel(), hotel("Hotel B", "hotel-b", "b@b.test")
    for h in (a, b):
        h["wifi"] = Amenity.objects.create(tenant=h["t"], name="Wifi")
        h["rooms"][0].amenities.add(h["wifi"])
        open_till(h["admin"])
        res = fd.check_in(book(h), user=h["admin"])
        pay.record_manual_payment(res, Decimal("40"), "cash", user=h["admin"])
    record = make_backup()
    assert record.verified_ok, record.error
    path = backup_env / record.key
    return a, b, path


def damage(h):
    lose(Receipt.objects.filter(tenant=h["t"]))
    lose(Room.amenities.through.objects.filter(amenity=h["wifi"]))
    lose(Amenity.objects.filter(pk=h["wifi"].pk))


def test_preview_changes_nothing_then_restore_brings_back_only_what_is_missing(saved):
    a, b, path = saved
    damage(a)
    damage(b)
    Room.objects.filter(pk=a["rooms"][1].pk).update(number="99")  # edited since the backup
    blob = path.read_bytes()

    preview = restore_hotel(blob, "hotel-a")
    assert preview["rooms.amenity"]["missing"] == 1 and preview["payments.receipt"]["missing"] == 1
    assert preview["rooms.room"]["different"] >= 1
    assert not Amenity.objects.filter(tenant=a["t"]).exists() and not AuditLog.objects.filter(
        action="backup.hotel_restored").exists()

    restore_hotel(blob, "hotel-a", apply=True)
    assert list(a["rooms"][0].amenities.values_list("pk", flat=True)) == [a["wifi"].pk]
    assert Receipt.objects.filter(tenant=a["t"]).count() == 1
    assert Room.objects.get(pk=a["rooms"][1].pk).number == "99"  # never overwritten
    assert not Amenity.objects.filter(tenant=b["t"]).exists()  # the other hotel is left alone
    assert AuditLog.objects.get(action="backup.hotel_restored").tenant_id == a["t"].pk
    assert all(not c["missing"] for c in restore_hotel(blob, "hotel-a", apply=True).values())  # safe to repeat


def test_a_record_created_since_that_clashes_stops_the_whole_restore(saved):
    a, _, path = saved
    damage(a)
    Amenity.objects.create(tenant=a["t"], name="Wifi")
    with pytest.raises(BackupError, match="Nothing was changed"):
        restore_hotel(path.read_bytes(), "hotel-a", apply=True)
    assert not Receipt.objects.filter(tenant=a["t"]).exists()


def test_invoice_numbers_already_used_are_not_issued_again(saved):
    a, _, path = saved
    InvoiceCounter.objects.create(tenant=a["t"], kind="invoice", last=7)
    record = make_backup()
    blob = (path.parents[2] / record.key).read_bytes()
    InvoiceCounter.objects.filter(tenant=a["t"]).delete()
    restore_hotel(blob, "hotel-a", apply=True)
    assert InvoiceCounter.objects.get(tenant=a["t"], kind="invoice").last == 7
    assert not Invoice.objects.filter(tenant=a["t"]).exists()


def test_the_command_previews_unless_confirmed_and_names_a_missing_hotel(saved):
    a, _, path = saved
    damage(a)
    out = io.StringIO()
    call_command("restore_hotel", "hotel-a", str(path), stdout=out)
    assert "Preview only" in out.getvalue() and not Receipt.objects.filter(tenant=a["t"]).exists()
    with pytest.raises(CommandError, match="exactly RESTORE"):
        call_command("restore_hotel", "hotel-a", str(path), confirm="yes")
    with pytest.raises(CommandError, match="no hotel"):
        call_command("restore_hotel", "nowhere", str(path))
    call_command("restore_hotel", "hotel-a", str(path), confirm="RESTORE", stdout=out)
    assert Receipt.objects.filter(tenant=a["t"]).count() == 1 and Payment.objects.filter(tenant=a["t"]).count() == 1
