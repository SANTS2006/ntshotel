"""Booking invoices: issuing them and drawing them as PDFs. Figures come only from stored amounts.

Sierra Leone's Goods and Services Tax Act 2009 shaped three rules here: only one original is produced and later
prints are marked as copies (s.35), over- and under-charges are corrected by credit and debit notes (s.32), and
documents are kept in order and never deleted (s.36). It does NOT make these fiscal invoices: GST-registered
businesses must also use the tax authority's electronic cash register, whose number can be recorded against each one.

An invoice is *issued* (numbered and frozen) when the charges are final: at check-out, or when a cancellation or
no-show fee is charged. Before that the guest gets an unnumbered interim or pro forma document built from live data.
Numbers run per hotel without gaps. Whether this satisfies a particular tax authority is for the hotel to confirm.
"""
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from django.db import transaction
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.audit_logs.service import log_action
from apps.frontdesk.models import Folio, FolioLine
from apps.reservations.models import Reservation
from apps.reservations.services import BookingError

from .models import Invoice, InvoiceCounter, InvoiceRecord

RELEASED = ("cancelled", "no_show", "refunded", "expired")
MONEY_BACK = (FolioLine.Kind.PAYMENT, FolioLine.Kind.REFUND)
ZERO = Decimal("0.00")


def money(value):
    return f"{value:,.2f}"


def _parties(res):
    tenant, guest, company = res.tenant, res.guest, res.corporate_account
    buyer = ({"name": company.name, "address": company.address, "tax_number": company.tax_number} if company
             else {"name": guest.full_name, "address": guest.address, "tax_number": ""})
    return {
        "seller": {"name": tenant.name, "address": f"{tenant.address}, {tenant.city}".strip(", "),
                   "phone": tenant.contact_phone, "email": tenant.contact_email,
                   "tax_number": tenant.settings.get("tax_registration_number", "")},
        "buyer": buyer,
        "guest": guest.full_name,
        "booking": f"{res.reference}, {res.check_in} to {res.check_out}",
    }


def _folio_figures(folio):
    """(lines, tax, total, paid): payments and refunds, and their reversals, are not part of the invoiced charges."""
    lines, tax, total, paid = [], ZERO, ZERO, ZERO
    for line in folio.lines.select_related("reverses"):
        kind = line.reverses.kind if line.reverses_id else line.kind
        if kind in MONEY_BACK:
            paid -= line.amount
            continue
        total += line.amount
        if kind == FolioLine.Kind.TAX:
            tax += line.amount
        else:
            lines.append([line.created_at.date().isoformat(), line.description, money(line.amount)])
    return lines, tax, total, paid


def _final_figures(res):
    """What a numbered invoice would say now, or None while the charges are not final."""
    folio = Folio.objects.filter(reservation=res).first()
    if folio:
        return _folio_figures(folio) if folio.status == Folio.Status.CLOSED else None
    if res.status in RELEASED and res.cancellation_fee > 0:
        label = f"Cancellation or no-show fee ({res.status.replace('_', ' ')})"
        return [["", label, money(res.cancellation_fee)]], ZERO, res.cancellation_fee, res.amount_paid
    return None


NOTE_SUFFIX = {Invoice.Kind.CREDIT_NOTE: "-CN", Invoice.Kind.DEBIT_NOTE: "-DN"}


def _take_number(tenant, kind):
    InvoiceCounter.objects.get_or_create(tenant=tenant, kind=kind)
    counter = InvoiceCounter.objects.select_for_update().get(tenant=tenant, kind=kind)
    counter.last += 1
    counter.save(update_fields=["last"])
    prefix = (tenant.settings.get("invoice_prefix") or "INV") + NOTE_SUFFIX.get(kind, "")
    return counter.last, f"{prefix}-{counter.last:06d}"


def _adjusted(invoice, kind):
    return sum((note.total for note in invoice.adjustments.all() if note.kind == kind), ZERO)


def outstanding(invoice):
    """The invoice total less its credit notes, plus its debit notes."""
    return invoice.total - _adjusted(invoice, Invoice.Kind.CREDIT_NOTE) + _adjusted(invoice, Invoice.Kind.DEBIT_NOTE)


def current_invoice(res):
    """The latest invoice for a booking that has not been credited in full."""
    for invoice in res.invoices.filter(kind=Invoice.Kind.INVOICE).order_by("-sequence"):
        if outstanding(invoice) > 0 or invoice.total == 0:
            return invoice
    return None


def revenue_effect(document, first_invoice_id):
    """How an issued document changes what the booking's charges say: the first invoice restates them (no change),
    a credit note takes away, a debit note or a replacement invoice adds."""
    if document.kind == Invoice.Kind.CREDIT_NOTE:
        return -1
    if document.kind == Invoice.Kind.DEBIT_NOTE:
        return 1
    return 0 if document.pk == first_invoice_id else 1


def net_credit(res):
    """What the notes have taken off the booking's charges (negative if they added to them)."""
    documents = list(Invoice.objects.filter(reservation=res).order_by("sequence"))
    first = next((d.pk for d in documents if d.kind == Invoice.Kind.INVOICE), None)
    return -sum((d.total * revenue_effect(d, first) for d in documents), ZERO)


@transaction.atomic
def issue_invoice(reservation, *, user=None, request=None, again=False):
    """Number and freeze the invoice. Returns the existing one if there is one, or None if charges are not final.

    A fully credited invoice is only replaced when `again` is asked for explicitly.
    """
    res = Reservation.objects.select_for_update(of=("self",)) \
        .select_related("tenant", "guest", "corporate_account").get(pk=reservation.pk)
    existing = current_invoice(res)
    if existing:
        return existing
    if not again and res.invoices.filter(kind=Invoice.Kind.INVOICE).exists():
        return None
    figures = _final_figures(res)
    if figures is None:
        return None
    lines, tax, total, paid = figures
    sequence, number = _take_number(res.tenant, Invoice.Kind.INVOICE)
    invoice = Invoice.objects.create(
        tenant=res.tenant, branch=res.branch, reservation=res, kind=Invoice.Kind.INVOICE, sequence=sequence,
        number=number, currency=res.currency, tax_amount=tax, total=total, paid_at_issue=paid, issued_by=user,
        content={**_parties(res), "date": str(timezone.localdate()), "lines": lines})
    log_action("invoice.issued", request=request, user=user, tenant=res.tenant, branch=res.branch, resource=invoice,
               new={"number": number, "total": str(total)})
    return invoice


@transaction.atomic
def issue_note(invoice, kind, *, amount, reason, user, request=None):
    """A credit note (charged too much) or debit note (too little). Moves no money; refunds and payments do."""
    Reservation.objects.select_for_update(of=("self",)).get(pk=invoice.reservation_id)
    invoice = Invoice.objects.select_related("tenant", "reservation").get(pk=invoice.pk)
    credit = kind == Invoice.Kind.CREDIT_NOTE
    word = "credit" if credit else "debit"
    if invoice.kind != Invoice.Kind.INVOICE:
        raise BookingError(f"Only an invoice can be {word}ed.")
    reason = reason.strip()
    if not reason:
        raise BookingError(f"Say why the invoice is being {word}ed.")
    left = outstanding(invoice)
    if amount <= 0 or (credit and amount > left):
        limit = f" and at most {money(left)} {invoice.currency}" if credit else ""
        raise BookingError(f"The {word} must be more than 0{limit}.")
    if not credit and left <= 0:
        raise BookingError("A fully credited invoice cannot be debited; issue a replacement.")
    # tax moves in proportion; the last credit takes the remainder so nothing is lost to rounding
    tax = (invoice.tax_amount * amount / invoice.total).quantize(Decimal("0.01")) if invoice.total else ZERO
    if credit and amount == left:
        tax = invoice.tax_amount - _adjusted_tax(invoice)
    sequence, number = _take_number(invoice.tenant, kind)
    note = Invoice.objects.create(
        tenant=invoice.tenant, branch=invoice.branch, reservation=invoice.reservation, kind=kind, sequence=sequence,
        number=number, currency=invoice.currency, tax_amount=tax, total=amount, credits=invoice, reason=reason,
        issued_by=user,
        content={**{k: invoice.content[k] for k in ("seller", "guest", "booking")},
                 **({"buyer": invoice.content["buyer"]} if "buyer" in invoice.content else {}),
                 "date": str(timezone.localdate()),
                 "lines": [["", f"{word.title()} against {invoice.number}: {reason}", money(amount)]]})
    log_action(f"invoice.{word}ed", request=request, user=user, tenant=invoice.tenant, branch=invoice.branch,
               resource=note, new={"number": number, "against": invoice.number, "amount": str(amount)})
    return note


def _adjusted_tax(invoice):
    """Tax already taken off by credit notes, less tax added by debit notes."""
    return sum((n.tax_amount if n.kind == Invoice.Kind.CREDIT_NOTE else -n.tax_amount
                for n in invoice.adjustments.all()), ZERO)


@transaction.atomic
def set_fiscal_reference(invoice, reference, *, user, request=None):
    record, _ = InvoiceRecord.objects.get_or_create(invoice=invoice)
    record = InvoiceRecord.objects.select_for_update().get(pk=record.pk)
    reference = reference.strip()
    if not reference:
        raise BookingError("Enter the number printed by the cash register.")
    if record.fiscal_reference:
        raise BookingError("A fiscal number is already recorded for this document.")
    record.fiscal_reference = reference
    record.save(update_fields=["fiscal_reference"])
    log_action("invoice.fiscal_reference", request=request, user=user, tenant=invoice.tenant, branch=invoice.branch,
               resource=invoice, new={"reference": reference})
    return invoice


@transaction.atomic
def _take_original(invoice, user):
    """"ORIGINAL" the first time a document is produced, "COPY" ever after."""
    InvoiceRecord.objects.get_or_create(invoice=invoice)
    record = InvoiceRecord.objects.select_for_update().get(invoice=invoice)
    if record.original_taken_at:
        return "COPY", record.fiscal_reference
    record.original_taken_at, record.original_taken_by = timezone.now(), user
    record.save(update_fields=["original_taken_at", "original_taken_by"])
    return "ORIGINAL", record.fiscal_reference


def issued_content(invoice):
    """(title, number, line rows, total rows) of an issued document."""
    kind = invoice.kind
    tax_label = "Tax"
    if invoice.tax_amount and invoice.total > invoice.tax_amount:
        tax_label = f"Tax ({invoice.tax_amount * 100 / (invoice.total - invoice.tax_amount):.1f}% of subtotal)"
    last = {"credit_note": "Total credited", "debit_note": "Total debited"}.get(kind, "Total")
    totals = [["Subtotal", money(invoice.total - invoice.tax_amount)], [tax_label, money(invoice.tax_amount)],
              [last, money(invoice.total)]]
    if kind == Invoice.Kind.INVOICE:
        totals.append(["Paid when issued", money(invoice.paid_at_issue)])
        paid_now = Reservation.objects.values_list("amount_paid", flat=True).get(pk=invoice.reservation_id)
        later = paid_now - invoice.paid_at_issue
        if later:
            totals.append(["Paid or refunded since", money(later)])
        for label, sign, wanted in (("Credit notes", -1, Invoice.Kind.CREDIT_NOTE),
                                    ("Debit notes", 1, Invoice.Kind.DEBIT_NOTE)):
            amount = _adjusted(invoice, wanted)
            if amount:
                totals.append([label, money(amount * sign)])
        balance = outstanding(invoice) - paid_now
        totals.append(["Balance due" if balance >= 0 else "Credit to guest", money(abs(balance))])
    return kind.replace("_", " ").upper(), invoice.number, invoice.content["lines"], totals


def invoice_content(res):
    """The current document for a booking: the issued invoice, or an unnumbered interim, statement or pro forma."""
    invoice = res.invoices.filter(kind=Invoice.Kind.INVOICE).order_by("-sequence").first()
    if invoice:
        return issued_content(invoice)
    folio = Folio.objects.filter(reservation=res).first()
    if folio:
        lines = [[line.created_at.date().isoformat(), line.description, money(line.amount)] for line in folio.lines.all()]
        balance = folio.balance
        totals = [["Balance due" if balance >= 0 else "Credit to guest", money(abs(balance))]]
        return "INTERIM INVOICE", f"INT-{res.reference}", lines, totals
    if res.status in RELEASED:
        lines = [["", f"Cancellation or no-show fee ({res.status.replace('_', ' ')})", money(res.cancellation_fee)]]
        owed = res.cancellation_fee - res.amount_paid
        totals = [["Paid", money(res.amount_paid)],
                  ["Balance due" if owed >= 0 else "Credit to guest", money(abs(owed))]]
        return "STATEMENT", f"ST-{res.reference}", lines, totals
    lines = [["", f"Room {a.room.number}" + (f" bed {a.bed.label}" if a.bed_id else "") +
              f", {a.check_in} to {a.check_out}", money(a.amount)]
             for a in res.allocations.filter(is_active=True).select_related("room", "bed")]
    if res.package_amount:
        lines.append(["", f"Package: {res.package.name}", money(res.package_amount)])
    totals = [["Subtotal", money(res.subtotal)]]
    if res.discount_amount:
        totals.append(["Discount", f"-{money(res.discount_amount)}"])
    totals += [["Tax", money(res.tax_amount)], ["Total", money(res.total)], ["Paid", money(res.amount_paid)],
               ["Balance due", money(res.balance)]]
    return "PRO FORMA INVOICE", f"PF-{res.reference}", lines, totals


def render_pdf(*, title, number, lines, totals, parties, date, currency, mark="", fiscal_reference=""):
    seller = parties["seller"]
    styles = getSampleStyleSheet()
    text = lambda value, style="BodyText": Paragraph(escape(value), styles[style])  # noqa: E731
    contact = " · ".join(v for v in (seller["address"], seller["phone"], seller["email"]) if v)
    story = [text(seller["name"], "Title"), text(contact)]
    if seller["tax_number"]:
        story.append(text(f"Tax registration number: {seller['tax_number']}"))
    story += [Spacer(1, 12), text(f"{title} - {mark}" if mark else title, "Heading2"), text(f"Number: {number}"),
              text(f"Date: {date}")]
    if fiscal_reference:
        story.append(text(f"Fiscal (cash register) number: {fiscal_reference}"))
    buyer = parties.get("buyer") or {"name": parties["guest"], "address": "", "tax_number": ""}
    story.append(text(f"To: {buyer['name']}" + (f", {buyer['address']}" if buyer["address"] else "")))
    if buyer["tax_number"]:
        story.append(text(f"Their tax registration number: {buyer['tax_number']}"))
    if buyer["name"] != parties["guest"]:
        story.append(text(f"Guest: {parties['guest']}"))
    story += [text(f"Booking: {parties['booking']}"), Spacer(1, 12)]
    body = [["Date", "Description", f"Amount ({currency})"]] + [[d, text(desc), amount] for d, desc, amount in lines]
    table = Table(body, colWidths=[70, 330, 100], repeatRows=1)
    table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.75, colors.black), ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]))
    summary = Table([["", label, amount] for label, amount in totals], colWidths=[270, 130, 100])
    summary.setStyle(TableStyle([("ALIGN", (2, 0), (2, -1), "RIGHT"), ("LINEABOVE", (1, 0), (-1, 0), 0.75, colors.black),
                                 ("FONTNAME", (1, -1), (-1, -1), "Helvetica-Bold")]))
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, title=f"{title} {number}").build(story + [table, Spacer(1, 8), summary])
    return buf.getvalue()


def issued_pdf(invoice, *, user=None):
    title, number, lines, totals = issued_content(invoice)
    mark, fiscal_reference = _take_original(invoice, user)
    return render_pdf(title=title, number=number, lines=lines, totals=totals, parties=invoice.content,
                      date=invoice.content["date"], currency=invoice.currency, mark=mark,
                      fiscal_reference=fiscal_reference)


def invoice_pdf(res, *, user=None):
    """The booking's current document. Issues the numbered invoice first if the charges are already final."""
    invoice = issue_invoice(res, user=user) or res.invoices.filter(kind=Invoice.Kind.INVOICE).order_by("-sequence").first()
    if invoice:
        return issued_pdf(invoice, user=user)
    title, number, lines, totals = invoice_content(res)
    return render_pdf(title=title, number=number, lines=lines, totals=totals, parties=_parties(res),
                      date=timezone.localdate(), currency=res.currency)
