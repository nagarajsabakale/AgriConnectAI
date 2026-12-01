"""Final invoice snapshots and PDF rendering."""

from datetime import timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select

from ..extensions import db
from ..models import Invoice


def ensure_paid_invoice(payment):
    """Create one immutable snapshot inside the verified payment transaction."""
    if payment.status != "PAID" or not payment.paid_at:
        raise ValueError("A final invoice requires a verified paid transaction.")
    if payment.gateway_payment_provider not in {"phonepe_pg", "paytm_pg"}:
        raise ValueError("A verified provider transaction is required for invoicing.")
    if payment.gateway_sandbox_mode == "simulator":
        raise ValueError("Simulated orders cannot receive final invoices.")
    existing = db.session.scalar(select(Invoice).where(Invoice.payment_id == payment.id))
    if existing is not None:
        return existing

    allocation = payment.allocation
    if allocation is None:
        raise ValueError("The paid transaction has no trade allocation.")
    listing = allocation.listing
    buyer, farmer = allocation.buyer, allocation.farmer
    issued_at = payment.paid_at
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=timezone.utc)
    issued_at = issued_at.astimezone(timezone.utc)
    is_sandbox = payment.gateway_environment == "SANDBOX"
    snapshot = {
        "invoice_number": f"AGRI-{issued_at:%Y%m%d}-{payment.id:08d}",
        "invoice_date": issued_at.isoformat(),
        "payment_status": "PAID · gateway verified",
        "document_label": "SANDBOX PAYMENT RECORD · NO REAL TRANSFER" if is_sandbox
        else "FINAL INVOICE · VERIFIED PAID TRANSACTION",
        "payment_reference": payment.client_order_id,
        "gateway_order_reference": payment.gateway_order_reference,
        "gateway_transaction_reference": payment.provider_transaction_reference,
        "gateway_provider": payment.gateway_payment_provider,
        "gateway_environment": payment.gateway_environment,
        "currency": payment.currency,
        "buyer": {"name": buyer.full_name, "email": buyer.email, "phone": buyer.phone},
        "farmer": {"name": farmer.full_name, "email": farmer.email, "phone": farmer.phone},
        "crop": {
            "name": listing.crop_name,
            "variety": listing.variety,
            "location": listing.location,
            "quality_grade": listing.quality_grade,
            "harvest_date": listing.harvest_date.isoformat() if listing.harvest_date else None,
        },
        "quantity": str(allocation.accepted_quantity),
        "quantity_unit": listing.quantity_unit,
        "unit_price": str(allocation.price_per_unit),
        "total_amount": str(payment.expected_amount),
    }
    invoice = Invoice(
        payment_id=payment.id,
        invoice_number=snapshot["invoice_number"],
        issued_at=issued_at,
        snapshot=snapshot,
    )
    db.session.add(invoice)
    db.session.flush()
    return invoice


def invoice_pdf(invoice):
    snapshot = invoice.snapshot
    styles = getSampleStyleSheet()
    story = [
        Paragraph("AgriConnect AI", styles["Title"]),
        Paragraph(escape(snapshot["document_label"]), styles["Heading2"]),
        Spacer(1, 5 * mm),
    ]
    rows = [
        ["Invoice number", snapshot["invoice_number"]],
        ["Invoice date (UTC)", snapshot["invoice_date"]],
        ["Payment status", snapshot["payment_status"]],
        ["Payment reference", snapshot["payment_reference"]],
        ["Gateway order", snapshot.get("gateway_order_reference") or "Not provided"],
        ["Gateway transaction reference", snapshot.get("gateway_transaction_reference") or "Not provided"],
        ["Provider", snapshot.get("gateway_provider") or "Not provided"],
        ["Currency", snapshot["currency"]],
    ]
    story.append(_table(rows))
    story.extend([Spacer(1, 5 * mm), Paragraph("Seller / Farmer", styles["Heading2"])])
    story.append(_table(_party_rows(snapshot["farmer"])))
    story.extend([Spacer(1, 4 * mm), Paragraph("Buyer", styles["Heading2"])])
    story.append(_table(_party_rows(snapshot["buyer"])))
    crop = snapshot["crop"]
    story.extend([Spacer(1, 4 * mm), Paragraph("Transaction details", styles["Heading2"])])
    story.append(_table([
        ["Crop", crop["name"]], ["Variety", crop.get("variety") or "Not specified"],
        ["Market location", crop["location"]], ["Quality", crop.get("quality_grade") or "Not specified"],
        ["Quantity", f"{snapshot['quantity']} {snapshot['quantity_unit']}"],
        ["Agreed unit price", f"{snapshot['currency']} {snapshot['unit_price']} per {snapshot['quantity_unit']}"],
        ["Total transaction amount", f"{snapshot['currency']} {snapshot['total_amount']}"],
    ]))
    story.extend([Spacer(1, 6 * mm), Paragraph(
        "This invoice records the AgriConnect trade and gateway-verified payment snapshot. "
        "It does not state or calculate GST or tax compliance.", styles["BodyText"]
    )])
    return _build_pdf(story)


def transaction_report_pdf(report):
    styles = getSampleStyleSheet()
    story = [Paragraph("AgriConnect AI · Transaction Report", styles["Title"])]
    story.append(Paragraph(f"Reporting period: {report['period_label']}", styles["BodyText"]))
    story.append(Paragraph("Verified paid value includes gateway-confirmed paid records; simulator orders are excluded. Live paid value counts LIVE environment records only.", styles["BodyText"]))
    story.append(Spacer(1, 4 * mm))
    summary = report["summary"]
    story.append(_table([
        ["Transactions", str(summary["transaction_count"])],
        ["Verified paid", str(summary["verified_paid_count"])],
        ["Verified paid value (sandbox included)", f"INR {summary['verified_paid_value']}"],
        ["Live paid value", f"INR {summary['live_paid_value']}"],
        ["Pending", str(summary["pending_count"])],
        ["Failed", str(summary["failed_count"])],
        ["Expired", str(summary["expired_count"])],
    ]))
    story.append(Spacer(1, 5 * mm))
    data = [["Date", "Invoice / payment", "Buyer", "Farmer", "Crop", "Quantity", "INR", "Status"]]
    for row in report["items"]:
        data.append([
            row["activity_date"], row["invoice_number"] or row["payment_reference"],
            row["buyer_name"], row["farmer_name"], row["crop_name"],
            f"{row['quantity']} {row['quantity_unit']}", row["amount"],
            f"{row['display_status']} ({row['environment']})" if row["environment"] == "SANDBOX" else row["display_status"],
        ])
    table = Table(data, repeatRows=1, colWidths=[15*mm, 28*mm, 23*mm, 23*mm, 22*mm, 21*mm, 18*mm, 18*mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#31543b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("GRID", (0, 0), (-1, -1), .35, colors.HexColor("#b8c5b8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f6f0")]),
    ]))
    story.append(table)
    return _build_pdf(story)


def _party_rows(party):
    return [["Name", party["name"]], ["Email", party["email"]], ["Phone", party["phone"]]]


def _table(rows):
    table = Table([[Paragraph(escape(str(a)), getSampleStyleSheet()["BodyText"]), Paragraph(escape(str(b)), getSampleStyleSheet()["BodyText"])] for a, b in rows], colWidths=[55*mm, 120*mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef3eb")),
        ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#cbd5c7")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _build_pdf(story):
    from io import BytesIO

    output = BytesIO()
    SimpleDocTemplate(output, pagesize=A4, rightMargin=16*mm, leftMargin=16*mm,
                      topMargin=15*mm, bottomMargin=15*mm, title="AgriConnect transaction document").build(story)
    return output.getvalue()
