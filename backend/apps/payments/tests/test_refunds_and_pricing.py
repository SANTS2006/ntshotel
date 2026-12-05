from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tests.test_core import make_hotel
from apps.cashiering import services as till
from apps.cashiering.testing import open_till
from apps.frontdesk import services as fd
from apps.frontdesk.models import Folio
from apps.marketing.models import CorporateAccount, Package, PackageItem, RateRule
from apps.operations.models import Service
from apps.payments import services as pay
from apps.payments.models import BookingRefund
from apps.reservations import services as rs
from apps.reservations.models import Guest, Reservation
from apps.rooms.models import Room, RoomCategory
from apps.tenants.models import Branch

pytestmark = pytest.mark.django_db
D = lambda n: date.today() + timedelta(days=n)  # noqa: E731
POLICY = {"free_days": 7, "fee_percent": "25", "no_show_fee_percent": "50"}


@pytest.fixture(autouse=True)
def _c():
    cache.clear()


def api(u):
    c = APIClient()
    c.force_authenticate(u)
    return c


@pytest.fixture
def h():
    t, admin = make_hotel("Hotel A", "hotel-a", "a@a.test")
    t.settings = {**t.settings, "timezone": "UTC", "tax_rate_percent": 0, "cancellation_policy": POLICY}
    t.timezone = "UTC"
    t.save()
    main = Branch.objects.get(tenant=t, is_main=True)
    cat = RoomCategory.objects.create(tenant=t, name="Std", base_price="100.00")
    rooms = [Room.objects.create(tenant=t, branch=main, category=cat, number=str(n), max_adults=2) for n in (101, 102, 103)]
    guest = Guest.objects.create(tenant=t, branch=main, full_name="Jane", email="j@x.test")
    desk = User.objects.create_user("desk@a.test", "Pw-Strong-123!", tenant=t, branch=main,
                                    role=t.roles.get(code="receptionist"))
    return dict(t=t, admin=admin, main=main, cat=cat, rooms=rooms, guest=guest, desk=desk)


def book(h, room=0, ci=2, co=4, **kw):
    return rs.create_reservation(tenant=h["t"], branch=h["main"], guest=h["guest"], items=[{"room": h["rooms"][room]}],
                                 check_in=D(ci), check_out=D(co), adults=1, source="walk_in", **kw)


def paid(h, res, amount, method="bank_transfer"):
    pay.record_manual_payment(res, Decimal(amount), method, user=h["admin"], external_reference="TX1")
    res.refresh_from_db()
    return res


# ---------------------------------------------------------------- cancellations and refunds
def test_late_cancellation_keeps_a_fee_and_the_rest_can_be_refunded_once(h):
    res = paid(h, book(h), "200")
    quote = rs.cancellation_quote(res)
    assert (quote["fee"], quote["refundable"], quote["still_owed"]) == (Decimal("50.00"), Decimal("150.00"), Decimal("0.00"))
    with pytest.raises(rs.BookingError):  # nothing to refund while the booking is live
        pay.refund_booking(res, amount=Decimal("1"), method="bank_transfer", reason="x", reference="R", user=h["admin"])
    res = rs.cancel_reservation(res, user=h["admin"])
    assert res.status == "cancelled" and res.cancellation_fee == Decimal("50.00")
    with pytest.raises(rs.BookingError):  # more than refundable
        pay.refund_booking(res, amount=Decimal("151"), method="bank_transfer", reason="x", reference="R", user=h["admin"])
    with pytest.raises(rs.BookingError):  # non-cash needs a reference
        pay.refund_booking(res, amount=Decimal("10"), method="bank_transfer", reason="x", user=h["admin"])
    refund = pay.refund_booking(res, amount=Decimal("150"), method="bank_transfer", reason="guest cancelled",
                                reference="R1", user=h["admin"])
    res.refresh_from_db()
    assert res.amount_paid == Decimal("50.00") and res.status == "cancelled"  # the fee was kept
    assert pay.refundable_amount(res) == 0
    with pytest.raises(PermissionError):
        refund.delete()


def test_free_cancellation_unpaid_hold_and_full_refund_status(h):
    early = paid(h, book(h, ci=30, co=32), "200")
    early = rs.cancel_reservation(early, user=h["admin"])
    assert early.cancellation_fee == 0
    pay.refund_booking(early, amount=Decimal("200"), method="mobile_money", reason="r", reference="M1", user=h["admin"])
    early.refresh_from_db()
    assert early.status == "refunded" and early.amount_paid == 0
    hold = book(h, room=1)
    Reservation.objects.filter(pk=hold.pk).update(status="awaiting_payment")  # an online booking never paid
    unpaid = rs.cancel_reservation(hold, user=h["admin"])
    assert unpaid.cancellation_fee == 0


def test_cash_refund_needs_money_in_the_drawer_and_shows_in_shift_totals(h):
    res = rs.cancel_reservation(paid(h, book(h, ci=30, co=32), "100"), user=h["admin"])
    shift = open_till(h["admin"], h["main"], "20")
    with pytest.raises(rs.BookingError):
        pay.refund_booking(res, amount=Decimal("100"), method="cash", reason="r", user=h["admin"])
    shift.opening_balance = Decimal("500")
    shift.save()
    pay.refund_booking(res, amount=Decimal("100"), method="cash", reason="r", user=h["admin"])
    totals = till.totals(shift)
    assert totals["refunds"] == Decimal("100.00") and totals["expected"] == Decimal("400.00")


def test_unpaid_fee_can_be_collected_but_not_more(h):
    res = paid(h, book(h), "10")
    res.status = "partially_paid"
    res = rs.cancel_reservation(res, user=h["admin"])
    assert res.cancellation_fee == Decimal("50.00")
    with pytest.raises(rs.BookingError):
        paid(h, res, "41")
    payment, _ = pay.record_manual_payment(res, Decimal("40"), "bank_transfer", user=h["admin"], external_reference="TX2")
    res.refresh_from_db()
    assert not payment.needs_review and res.amount_paid == Decimal("50.00") and res.status == "cancelled"


def test_no_show_only_from_arrival_date_and_waiver_needs_a_reason(h):
    future = paid(h, book(h), "200")
    with pytest.raises(rs.BookingError):
        rs.mark_no_show(future, user=h["admin"])
    today = paid(h, book(h, room=1, ci=0, co=2), "200")
    with pytest.raises(rs.BookingError):
        rs.mark_no_show(today, user=h["admin"], waive_fee=True)
    today = rs.mark_no_show(today, user=h["admin"])
    assert today.status == "no_show" and today.cancellation_fee == Decimal("100.00")
    assert pay.refundable_amount(today) == Decimal("100.00")


def test_refund_of_folio_credit_after_check_out(h):
    res = paid(h, book(h, ci=0, co=2), "250")
    res = fd.check_in(res, user=h["admin"])
    res = fd.check_out(res, user=h["admin"])
    folio = Folio.objects.get(reservation=res)
    assert folio.status == "closed" and folio.balance == Decimal("-50.00")
    pay.refund_booking(res, amount=Decimal("50"), method="bank_transfer", reason="overpaid", reference="R", user=h["admin"])
    assert folio.balance == 0 and pay.refundable_amount(Reservation.objects.get(pk=res.pk)) == 0


def test_refund_api_permissions_and_tenant_isolation(h):
    res = paid(h, book(h), "200")
    base = f"/api/v1/reservations/{res.pk}"
    assert api(h["desk"]).get(f"{base}/cancellation-quote/").data["fee"] == "50.00"
    assert api(h["desk"]).post(f"{base}/cancel/", {"waive_fee": True, "reason": "x"}).status_code == 403
    assert api(h["desk"]).post(f"{base}/cancel/", {}).status_code == 200
    body = {"amount": "10", "method": "bank_transfer", "reason": "r", "reference": "R"}
    assert api(h["desk"]).post(f"{base}/refunds/", body).status_code == 403
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).post(f"{base}/refunds/", body).status_code == 404
    assert api(h["admin"]).post(f"{base}/refunds/", body).status_code == 201
    assert api(h["admin"]).get(f"{base}/refunds/").data["refundable"] == "140.00"
    assert BookingRefund.objects.count() == 1


def test_customer_cancels_only_their_own_booking(h):
    def customer(email):
        return User.objects.create_user(email, "Pw-Strong-123!", tenant=h["t"], is_customer=True, email_verified=True)

    jane, joe = customer("jane@c.test"), customer("joe@c.test")
    h["guest"].user = jane
    h["guest"].save()
    res = paid(h, book(h), "200")
    url = f"/api/v1/my/bookings/{res.pk}/cancel/"
    assert api(joe).post(url).status_code == 404
    assert api(jane).get(url).data["fee"] == "50.00"
    assert api(jane).post(url).status_code == 200
    assert api(jane).post(url).status_code == 400  # already cancelled


def test_policy_endpoint(h):
    url = "/api/v1/hotel/policies/"
    new = {"free_days": 3, "fee_percent": "10", "no_show_fee_percent": "100"}
    assert api(h["desk"]).get(url).data["free_days"] == "7"
    assert api(h["desk"]).put(url, new).status_code == 403
    assert api(h["admin"]).put(url, {**new, "fee_percent": "101"}).status_code == 400
    assert api(h["admin"]).put(url, new).status_code == 200
    h["t"].refresh_from_db()
    assert rs.cancellation_policy(h["t"])["free_days"] == 3


# ---------------------------------------------------------------- pricing
def rule(h, **kw):
    kw.setdefault("adjustment", "percent")
    return RateRule.objects.create(tenant=h["t"], name=kw.pop("name", "r"), **kw)


def test_highest_priority_rule_wins_each_night_and_price_is_locked_in(h):
    weekend_day = D(2).weekday()
    rule(h, weekdays=[weekend_day], value="50")                                              # +50% on the first night
    season = rule(h, start_date=D(3), end_date=D(3), adjustment="price", value="80", priority=5)  # second night
    rule(h, start_date=D(3), end_date=D(3), value="900", priority=1)                          # outranked
    res = book(h, ci=2, co=5)
    alloc = res.allocations.get()
    assert [str(v) for v in alloc.rates_between(D(2), D(5)).values()] == ["150.00", "80.00", "100.00"]
    assert res.subtotal == Decimal("330.00") and alloc.price_per_night == Decimal("110.00")
    season.value = Decimal("500")  # a later price change must not alter an agreed booking
    season.save()
    res.status = "confirmed"
    res.save()
    assert res.allocations.get().amount == Decimal("330.00")


def test_check_in_and_extension_use_nightly_prices(h):
    rule(h, start_date=D(1), end_date=D(2), adjustment="amount", value="30")
    res = book(h, ci=0, co=2)  # 100 + 130
    res = fd.check_in(res, user=h["admin"])
    assert Folio.objects.get(reservation=res).balance == Decimal("230.00")
    res = fd.extend_stay(res, D(4), user=h["admin"])  # 130 + 100
    assert Folio.objects.get(reservation=res).balance == Decimal("460.00")
    assert res.allocations.get().amount == Decimal("460.00") and res.total == Decimal("460.00")
    assert nights(res) == ["100.00", "130.00", "130.00", "100.00"]  # each night keeps its own price


def test_package_adds_extras_discounts_the_room_and_posts_to_folio(h):
    spa = Service.objects.create(tenant=h["t"], name="Spa", category="wellness", price="40.00")
    package = Package.objects.create(tenant=h["t"], name="Relax", price="30.00", room_discount_percent="10", min_nights=2)
    PackageItem.objects.create(package=package, service=spa, quantity=1)
    with pytest.raises(rs.BookingError):
        book(h, ci=0, co=1, package_id=package.pk)          # too short
    with pytest.raises(rs.BookingError):
        book(h, ci=0, co=2, package_id=package.pk, promo_code="ANY")
    res = book(h, ci=0, co=2, package_id=package.pk)
    assert (res.subtotal, res.discount_amount, res.total) == (Decimal("230.00"), Decimal("20.00"), Decimal("210.00"))
    res = fd.check_in(res, user=h["admin"])
    folio = Folio.objects.get(reservation=res)
    assert folio.balance == Decimal("210.00")
    assert list(folio.lines.values_list("kind", flat=True)) == ["room_charge", "package", "discount"]
    public = api(h["admin"]).get("/api/v1/public/hotels/hotel-a/packages/").data
    assert public[0]["includes"] == ["1 x Spa"]


def test_pricing_api_validation_and_isolation(h):
    admin = api(h["admin"])
    url = "/api/v1/rate-rules/"
    assert admin.post(url, {"name": "x", "adjustment": "percent", "value": "10"}, format="json").status_code == 400
    ok = admin.post(url, {"name": "Weekend", "kind": "weekend", "weekdays": [4, 5], "adjustment": "percent",
                          "value": "20"}, format="json")
    assert ok.status_code == 201, ok.data
    assert api(h["desk"]).post(url, {}, format="json").status_code == 403
    _, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    assert api(other).patch(f"{url}{ok.data['id']}/", {"value": "1"}, format="json").status_code == 404
    foreign = api(other).post(url, {"name": "y", "weekdays": [1], "adjustment": "percent", "value": "5",
                                    "category": str(h["cat"].pk)}, format="json")
    assert foreign.status_code == 400
    package = admin.post("/api/v1/packages/", {"name": "P", "price": "10", "items": []}, format="json")
    assert package.status_code == 201, package.data
    stay = api(h["admin"]).get("/api/v1/public/hotels/hotel-a/availability/",
                               {"check_in": D(2), "check_out": D(9), "adults": 1})
    assert stay.data["rooms"][0]["stay_price"] == "740.00"  # 5 x 100 + Friday and Saturday at 120


# ---------------------------------------------------------------- long-stay, occupancy and corporate rates
def nights(res):
    a = res.allocations.get()
    return [str(v) for v in a.rates_between(a.check_in, a.check_out).values()]


def test_long_stay_rate_applies_by_total_length_including_extensions(h):
    rule(h, kind="long_stay", min_nights=3, value="-10")
    assert nights(book(h, ci=0, co=2)) == ["100.00", "100.00"]
    assert nights(book(h, room=1, ci=0, co=3)) == ["90.00"] * 3
    short = fd.check_in(book(h, room=2, ci=0, co=2), user=h["admin"])
    short = fd.extend_stay(short, D(3), user=h["admin"])  # now three nights: only the new night is repriced
    assert nights(short) == ["100.00", "100.00", "90.00"]


def test_occupancy_rate_starts_once_the_category_is_full_enough(h):
    rule(h, kind="occupancy", min_occupancy_percent=60, value="50")
    assert nights(book(h, ci=2, co=3)) == ["100.00"]          # 0 of 3 taken
    assert nights(book(h, room=1, ci=2, co=3)) == ["100.00"]  # 1 of 3 (33%)
    assert nights(book(h, room=2, ci=2, co=3)) == ["150.00"]  # 2 of 3 (67%)


def test_corporate_rate_is_staff_only_isolated_and_not_combinable(h):
    admin = api(h["admin"])
    made = admin.post("/api/v1/corporate-accounts/", {"name": "Acme", "discount_percent": "20"}, format="json")
    assert made.status_code == 201, made.data
    assert admin.post("/api/v1/corporate-accounts/", {"name": "Bad", "discount_percent": "120"}, format="json").status_code == 400
    account = CorporateAccount.objects.get(pk=made.data["id"])
    body = {"guest": str(h["guest"].pk), "items": [{"room": str(h["rooms"][0].pk)}], "check_in": str(D(2)),
            "check_out": str(D(4)), "adults": 1, "corporate_account": str(account.pk)}
    ok = api(h["desk"]).post("/api/v1/reservations/", body, format="json")
    assert ok.status_code == 201, ok.data
    assert (ok.data["total"], ok.data["corporate_account"]) == ("160.00", account.pk)
    with pytest.raises(rs.BookingError):
        book(h, room=1, corporate_account=account, promo_code="X")
    other_tenant, other = make_hotel("Hotel B", "hotel-b", "b@b.test")
    foreign = CorporateAccount.objects.create(tenant=other_tenant, name="Theirs", discount_percent="99")
    assert api(h["desk"]).post("/api/v1/reservations/", {**body, "corporate_account": str(foreign.pk)},
                               format="json").status_code == 400
    assert api(other).patch(f"/api/v1/corporate-accounts/{account.pk}/", {"discount_percent": "1"},
                            format="json").status_code == 404
    assert admin.post("/api/v1/rate-rules/", {"name": "L", "kind": "long_stay", "adjustment": "percent", "value": "-5"},
                      format="json").status_code == 400
