from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A5
from reportlab.pdfgen import canvas

TITLES = {"payment": "PAYMENT RECEIPT", "refund": "REFUND RECEIPT", "reversal": "REVERSAL NOTE"}


def sale_receipt_pdf(entry):
    tenant = entry.tenant
    buf = BytesIO()
    width, height = A5
    c = canvas.Canvas(buf, pagesize=A5)
    c.setTitle(f"Receipt {entry.number}")
    c.setFillColor(HexColor(tenant.primary_color))
    c.rect(0, height - 70, width, 70, fill=1, stroke=0)
    c.setFillColor(HexColor("#ffffff"))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(30, height - 35, tenant.name[:45])
    c.setFont("Helvetica", 9)
    c.drawString(30, height - 52, f"{tenant.address}, {tenant.city}"[:70])
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica-Bold", 13)
    reversed_ = entry.entry == "payment" and entry.corrections.filter(entry="reversal").exists()
    c.drawString(30, height - 100, TITLES[entry.entry] + (" (REVERSED)" if reversed_ else ""))
    what = (f"Restaurant order {str(entry.order_id)[:8]}" if entry.order_id else entry.event.title)
    rows = [("Receipt no.", entry.number), ("Date", entry.created_at.strftime("%Y-%m-%d %H:%M UTC")), ("For", what[:45]),
            ("Method", entry.method.replace("_", " ")), ("Amount", f"{entry.currency} {entry.amount:,.2f}")]
    if entry.event_id:
        rows.insert(2, ("Client", entry.event.client_name[:45]))
    if entry.original_id:
        rows.append(("Original", entry.original.number))
    y = height - 130
    for label, value in rows:
        c.setFont("Helvetica", 9)
        c.drawString(30, y, label)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(130, y, str(value))
        y -= 20
    if entry.order_id:
        for line in entry.order.items.select_related("item")[:15]:
            c.setFont("Helvetica", 9)
            c.drawString(30, y, f"{line.quantity} x {line.item.name}"[:60])
            c.drawRightString(width - 30, y, f"{line.quantity * line.unit_price:,.2f}")
            y -= 14
    c.showPage()
    c.save()
    return buf.getvalue()
