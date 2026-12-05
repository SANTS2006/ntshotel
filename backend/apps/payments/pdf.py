from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A5
from reportlab.pdfgen import canvas


def receipt_pdf(receipt):
    p, res = receipt.payment, receipt.reservation
    tenant = res.tenant
    buf = BytesIO()
    width, height = A5
    c = canvas.Canvas(buf, pagesize=A5)
    c.setTitle(f"Receipt {receipt.number}")
    c.setFillColor(HexColor(tenant.primary_color))
    c.rect(0, height - 70, width, 70, fill=1, stroke=0)
    c.setFillColor(HexColor("#ffffff"))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(30, height - 35, tenant.name[:45])
    c.setFont("Helvetica", 9)
    c.drawString(30, height - 52, f"{tenant.address}, {tenant.city}"[:70])
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica-Bold", 13)
    c.drawString(30, height - 100, "PAYMENT RECEIPT" + (" (REVERSED)" if p.status == "reversed" else ""))
    rows = [("Receipt no.", receipt.number), ("Date", p.completed_at.strftime("%Y-%m-%d %H:%M UTC")),
            ("Guest", res.guest.full_name[:45]), ("Booking", res.reference), ("Stay", f"{res.check_in} to {res.check_out}"),
            ("Payment ref.", p.reference), ("Method", p.method.replace("_", " ")), ("Amount", f"{p.currency} {p.amount:,.2f}")]
    y = height - 130
    for label, value in rows:
        c.setFont("Helvetica", 9)
        c.drawString(30, y, label)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(130, y, str(value))
        y -= 20
    c.showPage()
    c.save()
    return buf.getvalue()
