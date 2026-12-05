"""Emails to guests about their bookings: confirmed, changed, cancelled, refunded.

Everything is sent only after the database change commits, and read fresh then, so an email never describes something
that was rolled back. A mail problem never undoes the booking.
"""
from html import escape

from django.conf import settings
from django.db import transaction

from apps.notifications.email import branded, send_email

from .models import GroupBooking, Reservation


def _later(fn):
    transaction.on_commit(fn, robust=True)


def _rows(pairs):
    return ('<table style="border-collapse:collapse">' + "".join(
        f'<tr><td style="padding:2px 12px 2px 0;color:#64748b">{escape(str(k))}</td><td>{escape(str(v))}</td></tr>'
        for k, v in pairs) + "</table>")


def _money(res):
    pairs = []
    if res.discount_amount:
        pairs.append(("Discount", f"{res.currency} {res.discount_amount}"))
    if res.tax_amount:
        pairs.append(("Tax", f"{res.currency} {res.tax_amount}"))
    pairs += [("Total", f"{res.currency} {res.total}"), ("Paid", f"{res.currency} {res.amount_paid}")]
    if res.balance > 0:
        pairs.append(("Balance", f"{res.currency} {res.balance}"))
    return pairs


def _stay(res):
    rooms = ", ".join(a.room.number + (f" bed {a.bed.label}" if a.bed else "")
                      for a in res.allocations.select_related("room", "bed") if a.is_active)
    options = res.tenant.settings
    return [("Booking", res.reference),
            ("Arrive", f"{res.check_in}, from {options.get('check_in_time', '14:00')}"),
            ("Leave", f"{res.check_out}, by {options.get('check_out_time', '11:00')}"),
            *([("Room", rooms)] if rooms else []),
            ("Guests", f"{res.adults} adult(s)" + (f", {res.children} child(ren)" if res.children else ""))]


def _send(tenant, guest, subject, title, intro, detail="", link=False):
    if not guest.email:
        return
    body = f"<p>Hello {escape(guest.full_name)},</p><p>{escape(intro)}</p>{detail}"
    if link and guest.user_id:
        url = f"{settings.FRONTEND_URL.rstrip('/')}/hotels/{tenant.slug}/my-bookings"
        body += f'<p><a href="{escape(url)}">See your bookings</a></p>'
    if tenant.contact_phone:
        body += f"<p>Questions? Call {escape(tenant.contact_phone)}.</p>"
    send_email(guest.email, f"{tenant.name}: {subject}", branded(tenant, title, body), sender_name=tenant.name)


def _load(pk):
    return Reservation.objects.select_related("tenant", "guest").get(pk=pk)


def _policy(tenant, option=""):
    from .terms import cancellation_sentence  # local: terms imports the booking services, which import this module
    return f"<p>{escape(cancellation_sentence(tenant, option))}</p>"


def confirmed(reservation):
    def go(pk=reservation.pk):
        res = _load(pk)
        _send(res.tenant, res.guest, f"booking {res.reference} confirmed", "Your booking is confirmed",
              "We have your booking.", _rows(_stay(res) + _money(res)) + _policy(res.tenant, res.payment_option), link=True)
    _later(go)


def changed(reservation, what):
    def go(pk=reservation.pk):
        res = _load(pk)
        _send(res.tenant, res.guest, f"booking {res.reference} changed", "Your booking has changed", what,
              _rows(_stay(res) + _money(res)), link=True)
    _later(go)


def cancelled(reservation, *, no_show=False):
    def go(pk=reservation.pk):
        res = _load(pk)
        title = "You were recorded as not arriving" if no_show else "Your booking is cancelled"
        pairs = [("Booking", res.reference), ("Dates", f"{res.check_in} to {res.check_out}"),
                 ("Fee", f"{res.currency} {res.cancellation_fee}"), ("Paid", f"{res.currency} {res.amount_paid}")]
        if res.amount_paid > res.cancellation_fee:
            pairs.append(("To be refunded", f"{res.currency} {res.amount_paid - res.cancellation_fee}"))
        elif res.cancellation_fee > res.amount_paid:
            pairs.append(("Still to pay", f"{res.currency} {res.cancellation_fee - res.amount_paid}"))
        _send(res.tenant, res.guest, f"booking {res.reference} " + ("marked no-show" if no_show else "cancelled"),
              title, "Here is what was recorded.", _rows(pairs), link=True)
    _later(go)


def refunded(refund):
    def go(pk=refund.reservation_id, number=refund.number, amount=refund.amount, method=refund.method,
           reference=refund.reference):
        res = _load(pk)
        pairs = [("Booking", res.reference), ("Refund number", number), ("Amount", f"{res.currency} {amount}"),
                 ("Method", method.replace("_", " "))]
        if reference:
            pairs.append(("Transaction reference", reference))
        _send(res.tenant, res.guest, f"refund {number}", "Your refund", "We have recorded a refund to you.",
              _rows(pairs))
    _later(go)


def group_confirmed(group):
    """One email to the organiser for the whole group, not one per room."""
    def go(pk=group.pk):
        g = GroupBooking.objects.select_related("tenant", "organiser").get(pk=pk)
        members = list(g.reservations.select_related("guest").order_by("created_at"))
        total = sum(r.total for r in members if r.status not in ("cancelled", "expired", "no_show", "refunded"))
        pairs = [("Group booking", g.reference), ("Dates", f"{g.check_in} to {g.check_out}"),
                 ("Rooms", len(members)), ("Total", f"{g.tenant.currency} {total}")]
        names = "".join(f"<li>{escape(r.reference)}: {escape(r.guest.full_name)}</li>" for r in members)
        _send(g.tenant, g.organiser, f"group booking {g.reference} confirmed", "Your group booking is confirmed",
              "We have your group booking.", _rows(pairs) + f"<ul>{names}</ul>" + _policy(g.tenant))
    _later(go)


def group_cancelled(group, count, fees):
    def go(pk=group.pk):
        g = GroupBooking.objects.select_related("tenant", "organiser").get(pk=pk)
        _send(g.tenant, g.organiser, f"group booking {g.reference} cancelled", "Rooms cancelled",
              f"{count} room(s) of your group booking were cancelled.",
              _rows([("Group booking", g.reference), ("Cancellation fees", f"{g.tenant.currency} {fees}")]))
    _later(go)
