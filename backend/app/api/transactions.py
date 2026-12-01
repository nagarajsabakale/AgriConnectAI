"""Party-scoped final invoices, payment reports, and exports."""

import csv
import io
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, g, jsonify, request, send_file
from sqlalchemy import func, select

from ..extensions import db
from ..models import Invoice, Payment
from ..services.invoices import invoice_pdf, transaction_report_pdf
from .auth import roles_required

transactions_blueprint = Blueprint("transactions", __name__)
INVOICE_NUMBER_PATTERN = re.compile(r"^AGRI-[0-9]{8}-[0-9]{8}$")
DATE_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _error(message, status):
    return jsonify(status="error", message=message), status


def _success(message, data):
    return jsonify(status="success", message=message, data=data)


def _can_read_invoice(invoice):
    payment = invoice.payment
    return g.current_user.role == "ADMIN" or g.current_user.id in {payment.buyer_id, payment.farmer_id}


def _invoice_json(invoice):
    return {
        "id": invoice.id,
        "payment_id": invoice.payment_id,
        "invoice_number": invoice.invoice_number,
        "issued_at": invoice.issued_at.isoformat(),
        "snapshot": invoice.snapshot,
    }


@transactions_blueprint.get("/invoices")
@roles_required("BUYER", "FARMER", "ADMIN")
def list_invoices():
    query = select(Invoice).join(Payment, Payment.id == Invoice.payment_id)
    if g.current_user.role == "BUYER":
        query = query.where(Payment.buyer_id == g.current_user.id)
    elif g.current_user.role == "FARMER":
        query = query.where(Payment.farmer_id == g.current_user.id)
    rows = db.session.scalars(query.order_by(Invoice.issued_at.desc(), Invoice.id.desc())).all()
    return _success("Final invoice history.", {"items": [_invoice_json(row) for row in rows]})


@transactions_blueprint.get("/invoices/<int:invoice_id>")
@roles_required("BUYER", "FARMER", "ADMIN")
def get_invoice(invoice_id):
    invoice = db.session.get(Invoice, invoice_id)
    if invoice is None:
        return _error("Invoice was not found.", 404)
    if not _can_read_invoice(invoice):
        return _error("You cannot access this invoice.", 403)
    return _success("Final invoice snapshot.", {"invoice": _invoice_json(invoice)})


@transactions_blueprint.get("/invoices/<int:invoice_id>/pdf")
@roles_required("BUYER", "FARMER", "ADMIN")
def download_invoice(invoice_id):
    invoice = db.session.get(Invoice, invoice_id)
    if invoice is None:
        return _error("Invoice was not found.", 404)
    if not _can_read_invoice(invoice):
        return _error("You cannot access this invoice.", 403)
    if not INVOICE_NUMBER_PATTERN.fullmatch(invoice.invoice_number):
        return _error("Invoice filename is invalid.", 500)
    return send_file(io.BytesIO(invoice_pdf(invoice)), mimetype="application/pdf", as_attachment=True,
                     download_name=f"{invoice.invoice_number}.pdf", max_age=0)


def _period():
    today = datetime.now(timezone.utc).date()
    period = request.args.get("period", "monthly").lower()
    if period == "daily":
        start, end = today, today
    elif period == "weekly":
        start, end = today - timedelta(days=today.weekday()), today
    elif period == "monthly":
        start, end = today.replace(day=1), today
    elif period == "custom":
        start_text, end_text = request.args.get("start_date", ""), request.args.get("end_date", "")
        if not DATE_PATTERN.fullmatch(start_text) or not DATE_PATTERN.fullmatch(end_text):
            return None, "Custom reports require valid start_date and end_date in YYYY-MM-DD format."
        try:
            start = date.fromisoformat(start_text)
            end = date.fromisoformat(end_text)
        except ValueError:
            return None, "Custom reports require valid start_date and end_date in YYYY-MM-DD format."
        if start > end:
            return None, "start_date must not be after end_date."
    else:
        return None, "period must be daily, weekly, monthly, or custom."
    return {"period": period, "start": start, "end": end,
            "label": f"{start.isoformat()} through {end.isoformat()} (UTC activity date)"}, None


def _build_report():
    period, error = _period()
    if error:
        return None, _error(error, 400)
    activity = func.coalesce(Payment.paid_at, Payment.created_at)
    start_dt = datetime.combine(period["start"], time.min, tzinfo=timezone.utc)
    end_exclusive = datetime.combine(period["end"] + timedelta(days=1), time.min, tzinfo=timezone.utc)
    query = select(Payment, Invoice.id, Invoice.invoice_number).outerjoin(Invoice, Invoice.payment_id == Payment.id).where(
        activity >= start_dt, activity < end_exclusive,
        Payment.gateway_sandbox_mode.is_distinct_from("simulator"),
    )
    if g.current_user.role == "BUYER":
        query = query.where(Payment.buyer_id == g.current_user.id)
    elif g.current_user.role == "FARMER":
        query = query.where(Payment.farmer_id == g.current_user.id)
    results = db.session.execute(query.order_by(activity.desc(), Payment.id.desc())).all()

    items = []
    verified_paid_value = Decimal("0.00")
    live_paid_value = Decimal("0.00")
    live_paid_count = 0
    status_counts = {"pending_count": 0, "failed_count": 0, "expired_count": 0}
    buckets = {}
    for payment, invoice_id, invoice_number in results:
        allocation = payment.allocation
        listing = allocation.listing
        activity_dt = payment.paid_at or payment.created_at
        if activity_dt.tzinfo is None:
            activity_dt = activity_dt.replace(tzinfo=timezone.utc)
        activity_date = activity_dt.astimezone(timezone.utc).date().isoformat()
        verified_paid = (
            payment.status == "PAID"
            and payment.gateway_payment_provider in {"phonepe_pg", "paytm_pg"}
            and bool(payment.provider_transaction_reference)
            and payment.paid_at is not None
        )
        if verified_paid:
            verified_paid_value += Decimal(payment.expected_amount)
        completed_real = verified_paid and payment.gateway_environment == "LIVE"
        if completed_real:
            live_paid_value += Decimal(payment.expected_amount)
            live_paid_count += 1
        if payment.status in {"CREATED", "PENDING", "UNDER_REVIEW"}:
            status_counts["pending_count"] += 1
        elif payment.status == "FAILED":
            status_counts["failed_count"] += 1
        elif payment.status == "EXPIRED":
            status_counts["expired_count"] += 1
        buyer = payment.buyer
        farmer = payment.farmer
        row = {
            "payment_id": payment.id,
            "allocation_id": payment.allocation_id,
            "invoice_number": invoice_number,
            "invoice_id": invoice_id,
            "payment_reference": payment.client_order_id,
            "gateway_transaction_reference": payment.provider_transaction_reference,
            "activity_date": activity_date,
            "buyer_name": buyer.full_name,
            "farmer_name": farmer.full_name,
            "crop_name": listing.crop_name,
            "quantity": str(allocation.accepted_quantity),
            "quantity_unit": listing.quantity_unit,
            "unit_price": str(allocation.price_per_unit),
            "amount": str(payment.expected_amount),
            "currency": payment.currency,
            "status": payment.status,
            "verified_paid": verified_paid,
            "display_status": "UNVERIFIED PAID" if payment.status == "PAID" and not verified_paid
            else "PAID · VERIFIED" if verified_paid else payment.status,
            "completed_real": completed_real,
            "environment": payment.gateway_environment,
            "provider": payment.gateway_payment_provider,
        }
        items.append(row)
        bucket = buckets.setdefault(activity_date, {"date": activity_date, "transaction_count": 0,
                                                      "verified_paid_count": 0, "verified_paid_value": Decimal("0.00")})
        bucket["transaction_count"] += 1
        if verified_paid:
            bucket["verified_paid_count"] += 1
            bucket["verified_paid_value"] += Decimal(payment.expected_amount)

    summary = {
        "transaction_count": len(items),
        "verified_paid_count": sum(1 for row in items if row["verified_paid"]),
        "verified_paid_value": f"{verified_paid_value:.2f}",
        "live_paid_count": live_paid_count,
        "live_paid_value": f"{live_paid_value:.2f}",
        **status_counts,
    }
    report = {
        "period": period["period"], "period_label": period["label"],
        "start_date": period["start"].isoformat(), "end_date": period["end"].isoformat(),
        "summary": summary, "items": items,
        "daily_activity": [{**value, "verified_paid_value": f"{value['verified_paid_value']:.2f}"}
                           for _, value in sorted(buckets.items())],
    }
    return report, None


@transactions_blueprint.get("/transactions/report")
@roles_required("BUYER", "FARMER", "ADMIN")
def transaction_report():
    report, error = _build_report()
    return error if error else _success("Transaction report.", report)


@transactions_blueprint.get("/transactions/export.csv")
@roles_required("BUYER", "FARMER", "ADMIN")
def export_transactions_csv():
    report, error = _build_report()
    if error:
        return error
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    fields = ["activity_date", "invoice_number", "payment_reference", "gateway_transaction_reference",
              "buyer_name", "farmer_name", "crop_name", "quantity", "quantity_unit", "unit_price",
              "amount", "currency", "status", "verified_paid", "completed_real", "environment", "provider"]
    writer.writerow(fields)
    for row in report["items"]:
        writer.writerow([_csv_cell(row.get(key, "")) for key in fields])
    filename = f"agriconnect-transactions-{report['start_date']}-{report['end_date']}.csv"
    return _download_text(output.getvalue(), "text/csv; charset=utf-8", filename)


@transactions_blueprint.get("/transactions/export.pdf")
@roles_required("BUYER", "FARMER", "ADMIN")
def export_transactions_pdf():
    report, error = _build_report()
    if error:
        return error
    filename = f"agriconnect-transactions-{report['start_date']}-{report['end_date']}.pdf"
    return send_file(io.BytesIO(transaction_report_pdf(report)), mimetype="application/pdf",
                     as_attachment=True, download_name=filename, max_age=0)


def _csv_cell(value):
    text = str(value if value is not None else "")
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _download_text(value, mimetype, filename):
    return send_file(io.BytesIO(value.encode("utf-8-sig")), mimetype=mimetype,
                     as_attachment=True, download_name=filename, max_age=0)
