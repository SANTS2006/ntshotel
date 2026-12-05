import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from xml.dom.minidom import parseString

import pytest
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.audit_logs.models import AuditLog
from apps.backups import services as backups
from apps.backups.models import BackupRecord
from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.guestcare.models import Notification
from apps.marketing.models import Promotion
from apps.payments import services as pay
from apps.reports.export import to_csv
from apps.reservations import services as rs
from apps.reservations.models import Guest, Reservation
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch, Tenant

pytestmark = pytest.mark.django_db
D = lambda n: date.today() + timedelta(days=n)  # noqa: E731
PW = "Pw-Strong-123!"


@pytest.fixture(autouse=True)
def _c():
    cache.clear()


def api(u=None):
    c = APIClient()
    if u:
        c.force_authenticate(u)
    return c


def hotel(name="Hotel A", slug="hotel-a", email="a@a.test"):
    t, admin = make_hotel(name, slug, email)
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price="100.00")
    rooms = [Room.objects.create(tenant=t, branch=main, category=cat, number=str(n)) for n in (1, 2, 3)]
    cust = User.objects.create_user(f"c@{slug}.test", PW, tenant=t, is_customer=True, email_verified=True,
                                    full_name="Mariama Secretsurname")
    guest = Guest.objects.create(tenant=t, branch=main, full_name="=HYPERLINK(1)", user=cust)
    return dict(t=t, admin=admin, main=main, cat=cat, rooms=rooms, cust=cust, guest=guest)


@pytest.fixture
def h():
    return hotel()


def book(h, room=0, ci=0, co=2, **kw):
    return rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["rooms"][room]}],
                                 check_in=D(ci), check_out=D(co), adults=1, source="walk_in", **kw)


def promo(h, **kw):
    data = {"name": "Ten off", "code": "TEN", "kind": "percent", "value": "10", "valid_from": D(-1), "valid_to": D(30), **kw}
    return Promotion.objects.create(tenant=h["t"], **data)


def test_promo_discount_is_server_side_and_limited(h):
    h["t"].settings = {**h["t"].settings, "tax_rate_percent": 10}
    h["t"].save()
    p = promo(h, usage_limit=1, min_nights=2)
    with pytest.raises(rs.BookingError):
        book(h, co=1, promo_code="TEN")                                        # too short
    first = book(h, promo_code=" ten ")
    assert (first.subtotal, first.discount_amount, first.tax_amount, first.total) == (
        Decimal("200.00"), Decimal("20.00"), Decimal("18.00"), Decimal("198.00"))
    with pytest.raises(rs.BookingError):
        book(h, room=1, promo_code="TEN")                                      # used up
    rs.cancel_reservation(first, user=h["admin"])
    assert book(h, room=1, promo_code="TEN").promotion == p                    # cancellation frees the use
    other = hotel("Hotel B", "hotel-b", "b@b.test")
    with pytest.raises(rs.BookingError):
        book(other, promo_code="TEN")                                          # codes are per hotel
    fixed = promo(h, code="BIG", kind="fixed", value="9999")
    assert book(h, room=2, promo_code="BIG").discount_amount == Decimal("200.00") and fixed
    assert api(other["admin"]).get(f"/api/v1/promotions/{p.id}/").status_code == 404
    assert api(h["admin"]).post("/api/v1/promotions/", {"name": "x", "code": "ten", "kind": "percent", "value": "150",
                                                        "valid_from": D(0), "valid_to": D(1)}).status_code == 400


def test_only_completed_stays_can_be_reviewed_once_and_publishing_is_moderated(h):
    res = book(h, ci=0, co=1)
    body = {"reservation": str(res.id), "overall": 5, "cleanliness": 4, "staff": 5, "facilities": 3, "location": 4,
            "text": "Lovely"}
    guest = api(h["cust"])
    assert guest.post("/api/v1/my/reviews/", body).status_code == 400          # not stayed yet
    res = fd.check_in(res, user=h["admin"])
    res.folio.refresh_from_db()
    fd.record_payment(res.folio, res.total, "cash", user=h["admin"])
    fd.check_out(res, user=h["admin"])
    stranger = User.objects.create_user("e@x.test", PW, tenant=h["t"], is_customer=True, email_verified=True)
    assert api(stranger).post("/api/v1/my/reviews/", body).status_code == 404
    assert guest.post("/api/v1/my/reviews/", {**body, "overall": 6}).status_code == 400
    made = guest.post("/api/v1/my/reviews/", body)
    assert made.status_code == 201, made.data
    assert guest.post("/api/v1/my/reviews/", body).status_code == 400
    public = "/api/v1/public/hotels/hotel-a/reviews/"
    assert api().get(public).data["reviews"] == []                             # pending
    desk = User.objects.create_user("r@a.test", PW, tenant=h["t"], role=h["t"].roles.get(code="receptionist"))
    url = f"/api/v1/reviews/{made.data['id']}/moderate/"
    assert api(desk).post(url, {"status": "approved"}).status_code == 403
    assert api(h["admin"]).post(url, {"status": "approved", "response": "Thank you"}).status_code == 200
    shown = api().get(public).data
    assert shown["summary"]["count"] == 1 and shown["reviews"][0]["guest"] == "Mariama"
    assert "Secretsurname" not in str(shown) and res.reference not in str(shown)
    assert api().post(f"{public}{made.data['id']}/report/").status_code == 202
    assert Notification.objects.filter(user=h["admin"], kind="review_reported").count() == 1


def test_reports_use_real_data_export_and_respect_scope(h):
    open_till(h["admin"])
    res = fd.check_in(book(h, ci=0, co=1), user=h["admin"])
    pay.record_manual_payment(res, Decimal("40"), "cash", user=h["admin"])
    owner = api(h["admin"])
    q = f"?start={D(0)}&end={D(0)}"
    occ = owner.get("/api/v1/reports/occupancy/" + q).data
    assert occ["rows"][0][1:5] == [3, 1, 2, 33.3] and occ["summary"]["adr"] == "100.00" and occ["summary"]["revpar"] == "33.33"
    money = owner.get("/api/v1/reports/financial/" + q).data
    assert money["summary"]["money_received"] == "40.00" and money["summary"]["charges_posted"] == "100.00"
    assert money["summary"]["open_folio_balance_now"] == "60.00"
    assert owner.get("/api/v1/reports/bookings/" + q + "&group=month").data["summary"]["bookings"] == 1
    for name in [r["report"] for r in owner.get("/api/v1/reports/").data]:
        for fmt, magic in (("json", None), ("csv", b"\xef\xbb\xbf"), ("xlsx", b"PK"), ("pdf", b"%PDF")):
            r = owner.get(f"/api/v1/reports/{name}/{q}&export={fmt}")
            assert r.status_code == 200, (name, fmt, r.content[:200])
            if magic:
                assert r.content.startswith(magic), (name, fmt)
    book_xlsx = owner.get(f"/api/v1/reports/occupancy/{q}&export=xlsx").content
    parseString(zipfile.ZipFile(io.BytesIO(book_xlsx)).read("xl/worksheets/sheet1.xml"))      # well-formed
    text = to_csv({"columns": ["n"], "rows": [["=1+1"], [Decimal("-5")]], "summary": {}}).decode("utf-8-sig")
    assert "'=1+1" in text and "\n-5\r" in text                                  # text neutralised, numbers kept
    assert AuditLog.objects.filter(action="report.exported").exists()

    desk = User.objects.create_user("r@a.test", PW, tenant=h["t"], role=h["t"].roles.get(code="receptionist"))
    assert api(desk).get("/api/v1/reports/financial/").status_code == 403
    assert api(h["cust"]).get("/api/v1/reports/occupancy/").status_code == 403
    two = Branch.objects.create(tenant=h["t"], name="Two", code="TWO")
    manager = User.objects.create_user("bm@a.test", PW, tenant=h["t"], branch=two, role=h["t"].roles.get(code="branch_manager"))
    assert api(manager).get("/api/v1/reports/occupancy/" + q).data["summary"]["room_revenue_booked"] == "0.00"
    assert api(manager).get(f"/api/v1/reports/occupancy/{q}&branch={h['main'].id}").status_code == 403
    assert api(manager).get("/api/v1/reports/payroll/").status_code == 403
    other = hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other["admin"]).get("/api/v1/reports/financial/" + q).data["summary"]["money_received"] == "0.00"
    assert api(other["admin"]).get(f"/api/v1/reports/occupancy/{q}&branch={h['main'].id}").status_code == 404


@pytest.fixture
def backup_env(settings, tmp_path):
    settings.BACKUP_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.BACKUP_LOCAL_DIR = str(tmp_path)
    settings.BACKUP_STORAGE = "local"
    return tmp_path


def platform_admin():
    return User.objects.create_superuser("root@x.test", PW)


def make_backup(**kw):
    return backups.run_backup(BackupRecord.objects.create(storage="local", scope=kw.pop("scope", "platform"), **kw))


def test_backup_is_encrypted_verified_platform_only_and_detects_tampering(h, backup_env, django_capture_on_commit_callbacks):
    root = platform_admin()
    assert api(h["admin"]).get("/api/v1/platform/backups/").status_code == 403
    assert api(h["admin"]).post("/api/v1/platform/backups/").status_code == 403
    with django_capture_on_commit_callbacks(execute=True):
        assert api(root).post("/api/v1/platform/backups/", {"scope": "platform"}).status_code == 202
    record = BackupRecord.objects.get()
    assert record.status == "completed" and record.verified_ok and record.record_counts["tenants.tenant"] == 1
    path = backup_env / record.key
    blob = path.read_bytes()
    assert b"Hotel A" not in blob and b"a@a.test" not in blob
    path.write_bytes(blob[:-4] + b"AAAA")
    assert api(root).post(f"/api/v1/platform/backups/{record.id}/verify/").data["verified_ok"] is False


def test_hotel_export_contains_only_that_hotel(h, backup_env):
    book(h)
    other = hotel("Hotel B", "hotel-b", "b@b.test")
    book(other)
    record = make_backup(scope="tenant", tenant=h["t"])
    assert record.verified_ok, record.error
    content = backups._decode((backup_env / record.key).read_bytes()).decode()
    assert "a@a.test" in content and "b@b.test" not in content and str(other["t"].pk) not in content
    assert record.record_counts["reservations.reservation"] == 1
    with pytest.raises(backups.BackupError):
        backups.restore((backup_env / record.key).read_bytes())


def test_backup_refuses_without_key_or_r2_config_and_retention_keeps_newest(h, backup_env, settings):
    good_key = settings.BACKUP_ENCRYPTION_KEY
    settings.BACKUP_ENCRYPTION_KEY = ""
    bad = make_backup()
    assert bad.status == "failed" and "BACKUP_ENCRYPTION_KEY" in bad.error and not list(backup_env.rglob("*.enc"))
    settings.BACKUP_ENCRYPTION_KEY = good_key
    r2 = backups.run_backup(BackupRecord.objects.create(storage="r2", scope="platform"))
    assert r2.status == "failed" and "R2" in r2.error
    old, new = make_backup(), make_backup()
    BackupRecord.objects.filter(pk__in=[old.pk, new.pk]).update(created_at=old.created_at - timedelta(days=90))
    BackupRecord.objects.filter(pk=old.pk).update(created_at=old.created_at - timedelta(days=91))
    assert backups.apply_retention() == 1
    old.refresh_from_db()
    new.refresh_from_db()
    assert old.status == "purged" and new.status == "completed"
    assert (backup_env / new.key).exists() and not (backup_env / old.key).exists()


@pytest.mark.django_db(transaction=True)
def test_full_restore_round_trip_only_into_empty_database(backup_env):
    h = hotel()
    platform_admin()
    open_till(h["admin"])
    res = fd.check_in(book(h), user=h["admin"])
    pay.record_manual_payment(res, Decimal("40"), "cash", user=h["admin"])
    record = make_backup()
    assert record.verified_ok, record.error
    path = str(backup_env / record.key)
    with pytest.raises(CommandError, match="--confirm"):
        call_command("restore_backup", path)
    with pytest.raises(CommandError, match="not empty"):
        call_command("restore_backup", path, confirm="RESTORE")
    call_command("flush", interactive=False, verbosity=0)
    assert not Tenant.objects.exists()
    call_command("restore_backup", path, confirm="RESTORE", verbosity=0)
    assert Tenant.objects.get().name == "Hotel A"
    restored = Reservation.objects.get()
    assert restored.folio.balance == Decimal("160.00") and restored.payments.get().shift is not None
    assert User.objects.get(email="a@a.test").check_password(PW) is False  # invited admin keeps its own password hash
    assert User.objects.get(email="root@x.test").check_password(PW)
    assert AuditLog.objects.filter(action="backup.restored").exists()
