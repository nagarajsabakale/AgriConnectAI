"""Farmer-scoped gateway payments, reviews, and signed webhooks."""

import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..models import (
    Bid, FarmerPaymentMerchant, GatewayWebhookEvent, Payment, TradeAllocation,
)
from ..services.gateway_crypto import GatewayCredentialError, credential_fingerprint, encrypt_credential
from ..services.gateway_client import GatewayClient, GatewayError
from ..services.payment_gateway import (
    PaymentIntegrationError, apply_verified_order_status, initiate_or_reconcile,
    verify_payment_status,
)
from ..services.payments import PaymentStateError
from .auth import roles_required

payments_blueprint = Blueprint("payments", __name__)
logger = logging.getLogger(__name__)
MERCHANT_REFERENCE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
WEBHOOK_STATUSES = {
    "order.paid": "paid", "order.pending": "pending", "order.timeout": "pending",
    "order.failed": "failed", "order.expired": "expired", "order.under_review": "review",
}


def _success(message, data, status=200):
    return jsonify(status="success", message=message, data=data), status


def _error(message, status):
    return jsonify(status="error", message=message), status


def _body():
    value = request.get_json(silent=True)
    return value if request.is_json and isinstance(value, dict) else None


def _payment_json(payment, *, include_checkout=False):
    result = {
        "id": payment.id,
        "allocation_id": payment.allocation_id,
        "buyer_id": payment.buyer_id,
        "farmer_id": payment.farmer_id,
        "expected_amount": str(payment.expected_amount),
        "currency": payment.currency,
        "gateway_order_reference": payment.gateway_order_reference,
        "client_order_id": payment.client_order_id,
        "gateway_environment": payment.gateway_environment,
        "gateway_payment_provider": payment.gateway_payment_provider,
        "gateway_sandbox_mode": payment.gateway_sandbox_mode,
        "status": payment.status,
        "gateway_status": payment.gateway_status,
        "provider_transaction_reference": payment.provider_transaction_reference,
        "created_at": payment.created_at.isoformat() if payment.created_at else None,
        "updated_at": payment.updated_at.isoformat() if payment.updated_at else None,
        "paid_at": payment.paid_at.isoformat() if payment.paid_at else None,
    }
    if include_checkout and payment.status in {"CREATED", "PENDING", "UNDER_REVIEW"}:
        result["checkout_url"] = payment.gateway_payment_url
    return result


def _merchant_json(profile):
    return {
        "id": profile.id,
        "farmer_id": profile.farmer_id,
        "gateway_merchant_reference": profile.gateway_merchant_reference,
        "status": profile.status,
        "environment": profile.environment,
        "ownership_verified": profile.ownership_verified_at is not None,
        "ownership_verified_at": profile.ownership_verified_at.isoformat() if profile.ownership_verified_at else None,
        "credentials_configured": profile.credentials_configured,
        "reviewed_by": profile.reviewed_by,
        "created_at": profile.created_at.isoformat() if profile.created_at else None,
        "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
    }


def _has_open_payment(farmer_id):
    return db.session.scalar(select(Payment.id).where(
        Payment.farmer_id == farmer_id,
        Payment.status.in_(["CREATED", "PENDING", "UNDER_REVIEW"]),
    ).limit(1)) is not None


@payments_blueprint.post("/merchant-profile")
@roles_required("FARMER")
def submit_merchant_profile():
    body = _body()
    if body is None or set(body) != {"gateway_merchant_reference"}:
        return _error("Provide only gateway_merchant_reference. Gateway credentials are entered by an administrator.", 400)
    reference = body.get("gateway_merchant_reference")
    if not isinstance(reference, str) or not MERCHANT_REFERENCE.fullmatch(reference):
        return _error("gateway_merchant_reference must contain 1–64 letters, numbers, underscores or hyphens.", 400)
    try:
        profile = db.session.scalar(select(FarmerPaymentMerchant).where(
            FarmerPaymentMerchant.farmer_id == g.current_user.id
        ).with_for_update())
        if profile is not None and _has_open_payment(g.current_user.id):
            db.session.rollback()
            return _error("The merchant mapping cannot be replaced while payments are unsettled.", 409)
        created = profile is None
        if profile is None:
            profile = FarmerPaymentMerchant(
                farmer_id=g.current_user.id,
                gateway_merchant_reference=reference,
                status="PENDING_VERIFICATION",
                environment="SANDBOX",
            )
            db.session.add(profile)
        else:
            profile.gateway_merchant_reference = reference
            profile.status = "PENDING_VERIFICATION"
            profile.environment = "SANDBOX"
            profile.reviewed_by = None
            profile.ownership_verified_at = None
            profile.gateway_api_key_encrypted = None
            profile.gateway_api_secret_encrypted = None
            profile.gateway_webhook_secret_encrypted = None
            profile.gateway_key_fingerprint = None
        db.session.commit()
        return _success("Merchant reference submitted for administrator ownership verification.",
                        {"merchant_profile": _merchant_json(profile)}, 201 if created else 200)
    except IntegrityError:
        db.session.rollback()
        return _error("That gateway merchant reference is already linked to another farmer.", 409)
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Farmer payment merchant profile save failed.")
        return _error("Merchant profile is temporarily unavailable.", 503)


@payments_blueprint.get("/merchant-profile")
@roles_required("FARMER")
def get_merchant_profile():
    profile = db.session.scalar(select(FarmerPaymentMerchant).where(
        FarmerPaymentMerchant.farmer_id == g.current_user.id
    ))
    if profile is None:
        return _error("No gateway merchant reference has been submitted.", 404)
    return _success("Your merchant profile.", {"merchant_profile": _merchant_json(profile)})


@payments_blueprint.get("/admin/merchant-profiles")
@roles_required("ADMIN")
def admin_merchant_profiles():
    profiles = db.session.scalars(select(FarmerPaymentMerchant).order_by(
        FarmerPaymentMerchant.created_at, FarmerPaymentMerchant.id
    )).all()
    return _success("Merchant profiles for review.", {"items": [_merchant_json(row) for row in profiles]})


@payments_blueprint.patch("/admin/merchant-profiles/<int:profile_id>")
@roles_required("ADMIN")
def review_merchant_profile(profile_id):
    body = _body()
    allowed = {"status", "environment", "ownership_verified", "gateway_api_key",
               "gateway_api_secret", "gateway_webhook_secret"}
    if body is None or not {"status", "environment"}.issubset(body) or set(body) - allowed:
        return _error("Provide status and environment, with optional ownership verification and gateway credentials.", 400)
    status, environment = body.get("status"), body.get("environment")
    if status not in {"ACTIVE", "REJECTED", "SUSPENDED"} or environment not in {"SANDBOX", "LIVE"}:
        return _error("Invalid merchant review status or environment.", 400)
    profile = db.session.scalar(select(FarmerPaymentMerchant).where(
        FarmerPaymentMerchant.id == profile_id
    ).with_for_update())
    if profile is None:
        return _error("Merchant profile was not found.", 404)
    replacing = any(key in body for key in ("gateway_api_key", "gateway_api_secret", "gateway_webhook_secret"))
    if replacing and _has_open_payment(profile.farmer_id):
        db.session.rollback()
        return _error("Gateway credentials cannot be rotated while payments are unsettled.", 409)
    if replacing and (not isinstance(body.get("gateway_api_key"), str)
                      or not body["gateway_api_key"]
                      or not isinstance(body.get("gateway_api_secret"), str)
                      or not body["gateway_api_secret"]):
        db.session.rollback()
        return _error("Both gateway API key and API secret are required when replacing credentials.", 400)
    if status == "ACTIVE":
        if body.get("ownership_verified") is not True:
            db.session.rollback()
            return _error("An administrator must explicitly verify merchant ownership and settlement outside AgriConnect.", 409)
        if not profile.credentials_configured and not replacing:
            db.session.rollback()
            return _error("Gateway API credentials are required before activation.", 409)
    if replacing:
        api_key = body["gateway_api_key"].strip()
        api_secret = body["gateway_api_secret"].strip()
        if not api_key or not api_secret:
            db.session.rollback()
            return _error("Gateway API credentials must not be blank.", 400)
        if environment == "SANDBOX" and not api_key.startswith("test_key_"):
            db.session.rollback()
            return _error("Sandbox mappings must use the gateway's test API key.", 400)
        if environment == "LIVE" and api_key.startswith("test_key_"):
            db.session.rollback()
            return _error("Live mappings cannot use a gateway test API key.", 400)
        try:
            profile.gateway_key_fingerprint = credential_fingerprint(api_key)
            profile.gateway_api_key_encrypted = encrypt_credential(api_key)
            profile.gateway_api_secret_encrypted = encrypt_credential(api_secret)
            webhook_secret = body.get("gateway_webhook_secret")
            if webhook_secret is not None:
                if not isinstance(webhook_secret, str) or not webhook_secret.strip():
                    db.session.rollback()
                    return _error("gateway_webhook_secret must be non-empty when provided.", 400)
                profile.gateway_webhook_secret_encrypted = encrypt_credential(webhook_secret.strip())
            else:
                profile.gateway_webhook_secret_encrypted = None
        except GatewayCredentialError as exc:
            db.session.rollback()
            return _error(str(exc), 503)
    elif profile.environment != environment and profile.credentials_configured:
        db.session.rollback()
        return _error("Changing the gateway environment requires replacement credentials.", 409)

    profile.status = status
    profile.environment = environment
    profile.reviewed_by = g.current_user.id
    if status == "ACTIVE":
        profile.ownership_verified_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _error("These gateway credentials are already assigned to another farmer mapping.", 409)
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Administrator merchant profile review failed.")
        return _error("Merchant profile could not be updated.", 503)
    return _success("Merchant ownership review recorded.", {"merchant_profile": _merchant_json(profile)})


@payments_blueprint.get("/allocations/eligible")
@roles_required("BUYER")
def eligible_allocations():
    rows = db.session.execute(
        select(TradeAllocation, Bid).join(Bid, Bid.id == TradeAllocation.bid_id).where(
            TradeAllocation.buyer_id == g.current_user.id,
            Bid.status == "ACCEPTED",
        ).order_by(TradeAllocation.created_at.desc())
    ).all()
    items = []
    for allocation, _bid in rows:
        payment = db.session.scalar(select(Payment).where(Payment.allocation_id == allocation.id))
        items.append({
            "allocation_id": allocation.id,
            "crop_name": allocation.listing.crop_name,
            "accepted_quantity": str(allocation.accepted_quantity),
            "quantity_unit": allocation.listing.quantity_unit,
            "price_per_unit": str(allocation.price_per_unit),
            "total_amount": str(allocation.total_amount),
            "payment": _payment_json(payment, include_checkout=True) if payment else None,
        })
    return _success("Accepted allocations eligible for payment.", {"items": items})


@payments_blueprint.get("")
@roles_required("BUYER", "FARMER", "ADMIN")
def list_payments():
    query = select(Payment).order_by(Payment.created_at.desc(), Payment.id.desc())
    if g.current_user.role == "BUYER":
        query = query.where(Payment.buyer_id == g.current_user.id)
    elif g.current_user.role == "FARMER":
        query = query.where(Payment.farmer_id == g.current_user.id)
    payments = db.session.scalars(query.limit(100)).all()
    return _success("Payment activity.", {"items": [
        _payment_json(item, include_checkout=g.current_user.role == "BUYER") for item in payments
    ]})


@payments_blueprint.post("/allocations/<int:allocation_id>")
@roles_required("BUYER")
def initiate_payment(allocation_id):
    body = _body()
    if body not in (None, {}):
        return _error("Payment amount, buyer, farmer and merchant are derived from the accepted allocation.", 400)
    try:
        allocation = db.session.scalar(select(TradeAllocation).where(
            TradeAllocation.id == allocation_id
        ).with_for_update())
        if allocation is None:
            return _error("Accepted allocation was not found.", 404)
        if allocation.buyer_id != g.current_user.id:
            return _error("You cannot initiate payment for another buyer's allocation.", 403)
        bid = db.session.get(Bid, allocation.bid_id)
        if (bid is None or bid.status != "ACCEPTED" or allocation.accepted_quantity <= 0
                or allocation.price_per_unit <= 0):
            return _error("This trade allocation is not eligible for payment.", 409)
        derived_total = (Decimal(allocation.accepted_quantity) * Decimal(allocation.price_per_unit)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if derived_total != Decimal(allocation.total_amount):
            logger.warning("Allocation payment amount did not match accepted trade values.")
            return _error("The accepted allocation amount could not be verified.", 409)
        payment = db.session.scalar(select(Payment).where(Payment.allocation_id == allocation.id).with_for_update())
        created = payment is None
        if payment is None:
            profile = db.session.scalar(select(FarmerPaymentMerchant).where(
                FarmerPaymentMerchant.farmer_id == allocation.farmer_id
            ).with_for_update())
            if (profile is None or profile.status != "ACTIVE" or profile.ownership_verified_at is None
                    or not profile.credentials_configured):
                return _error("The farmer's merchant mapping is not ownership-verified and active.", 409)
            payment = Payment(
                allocation_id=allocation.id,
                buyer_id=allocation.buyer_id,
                farmer_id=allocation.farmer_id,
                expected_amount=derived_total,
                currency="INR",
                gateway_merchant_reference=profile.gateway_merchant_reference,
                client_order_id=f"agri-allocation-{allocation.id}",
                gateway_environment=profile.environment,
                status="CREATED",
            )
            db.session.add(payment)
            db.session.commit()
        elif payment.buyer_id != g.current_user.id:
            db.session.rollback()
            return _error("You cannot access this payment.", 403)
        payment = initiate_or_reconcile(payment.id)
        return _success("Gateway checkout is ready.", {"payment": _payment_json(payment, include_checkout=True)}, 201 if created else 200)
    except PaymentIntegrationError as exc:
        db.session.rollback()
        payment = db.session.scalar(select(Payment).where(Payment.allocation_id == allocation_id))
        logger.warning("Gateway order initiation/reconciliation did not complete.")
        if payment and payment.buyer_id == g.current_user.id:
            return jsonify(status="error", message=str(exc), data={"payment": _payment_json(payment, include_checkout=True)}), exc.status_code
        return _error(str(exc), exc.status_code)
    except IntegrityError:
        db.session.rollback()
        payment = db.session.scalar(select(Payment).where(Payment.allocation_id == allocation_id))
        if payment is not None and payment.buyer_id == g.current_user.id:
            try:
                payment = initiate_or_reconcile(payment.id)
                return _success("Existing gateway order reused.", {"payment": _payment_json(payment, include_checkout=True)})
            except PaymentIntegrationError as exc:
                return _error(str(exc), exc.status_code)
        return _error("Payment record could not be created for this allocation.", 409)
    except (SQLAlchemyError, PaymentStateError):
        db.session.rollback()
        logger.warning("Payment initiation failed.")
        return _error("Payment initiation is temporarily unavailable.", 503)


@payments_blueprint.post("/<int:payment_id>/refresh")
@roles_required("BUYER", "FARMER", "ADMIN")
def refresh_payment(payment_id):
    payment = db.session.get(Payment, payment_id)
    if payment is None:
        return _error("Payment record was not found.", 404)
    if g.current_user.id not in {payment.buyer_id, payment.farmer_id} and g.current_user.role != "ADMIN":
        return _error("You cannot refresh this payment.", 403)
    try:
        payment = verify_payment_status(payment_id)
    except PaymentIntegrationError as exc:
        db.session.rollback()
        return _error(str(exc), exc.status_code)
    except (SQLAlchemyError, PaymentStateError):
        db.session.rollback()
        logger.warning("Gateway payment status verification failed.")
        return _error("Payment status is temporarily unavailable.", 503)
    return _success("Payment status verified with the gateway.", {
        "payment": _payment_json(payment, include_checkout=g.current_user.role == "BUYER")
    })


@payments_blueprint.get("/<int:payment_id>")
@roles_required("BUYER", "FARMER", "ADMIN")
def get_payment(payment_id):
    payment = db.session.get(Payment, payment_id)
    if payment is None:
        return _error("Payment record was not found.", 404)
    if g.current_user.id not in {payment.buyer_id, payment.farmer_id} and g.current_user.role != "ADMIN":
        return _error("You cannot view this payment record.", 403)
    return _success("Payment record.", {"payment": _payment_json(
        payment, include_checkout=g.current_user.role == "BUYER"
    )})


@payments_blueprint.post("/webhook")
def gateway_webhook():
    raw = request.get_data(cache=True, as_text=False)
    if not raw or len(raw) > 128_000:
        return _error("Invalid webhook body.", 400)
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _error("Invalid webhook body.", 400)
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return _error("Invalid webhook event.", 400)
    data = payload["data"]
    event_id, event_type = payload.get("event_id"), payload.get("event")
    sequence = payload.get("event_sequence")
    client_order_id, order_id = data.get("client_order_id"), data.get("order_id")
    if (not isinstance(event_id, str) or not event_id or len(event_id) > 64
            or not isinstance(event_type, str) or event_type not in WEBHOOK_STATUSES
            or isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0
            or not isinstance(client_order_id, str) or not isinstance(order_id, str)):
        return _error("Invalid webhook event identity.", 400)
    if request.headers.get("X-Event-Id") != event_id or request.headers.get("X-Event") != event_type:
        return _error("Webhook headers do not match the signed event.", 400)
    header = request.headers.get("X-Signature", "")
    match = re.fullmatch(r"t=(\d+),v1=([0-9a-fA-F]{64})", header.strip())
    tolerance = int(current_app.config.get("GATEWAY_WEBHOOK_TOLERANCE_SECONDS", 300))
    signed_timestamp = match.group(1) if match else None
    if (not match
            or request.headers.get("X-Signature-Timestamp") != signed_timestamp
            or request.headers.get("X-Webhook-Timestamp") != signed_timestamp
            or abs(int(datetime.now(timezone.utc).timestamp()) - int(signed_timestamp)) > tolerance):
        return _error("Webhook signature timestamp is invalid or expired.", 401)

    payment = db.session.scalar(select(Payment).where(Payment.client_order_id == client_order_id))
    if payment is None:
        return _error("Payment order was not found.", 404)
    profile = db.session.scalar(select(FarmerPaymentMerchant).where(
        FarmerPaymentMerchant.farmer_id == payment.farmer_id,
        FarmerPaymentMerchant.gateway_merchant_reference == payment.gateway_merchant_reference,
    ))
    if profile is None or not profile.credentials_configured:
        return _error("Merchant mapping is unavailable.", 401)
    try:
        webhook_secret = profile.gateway_credentials()["webhook_secret"].encode("utf-8")
    except GatewayCredentialError:
        return _error("Webhook verification is unavailable.", 503)
    signed = (match.group(1) + ".").encode("ascii") + raw
    expected_signature = hmac.new(webhook_secret, signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_signature, match.group(2).lower()):
        return _error("Webhook signature is invalid.", 401)

    try:
        amount = Decimal(str(data.get("amount")))
    except (InvalidOperation, ValueError):
        return _error("Webhook amount is invalid.", 400)
    if (data.get("client_order_id") != payment.client_order_id
            or amount != Decimal(payment.expected_amount)
            or data.get("currency") != payment.currency
            or data.get("environment") != payment.gateway_environment.lower()
            or data.get("payment_provider") not in {"phonepe_pg", "paytm_pg"}
            or data.get("status") != WEBHOOK_STATUSES[event_type]
            or not order_id or len(order_id) > 64
            or (payment.gateway_order_reference and payment.gateway_order_reference != order_id)):
        return _error("Webhook does not match the expected farmer payment.", 400)

    try:
        payment = db.session.scalar(select(Payment).where(Payment.id == payment.id).with_for_update())
        duplicate = db.session.scalar(select(GatewayWebhookEvent).where(GatewayWebhookEvent.event_id == event_id))
        if duplicate is not None:
            db.session.rollback()
            return _success("Duplicate webhook acknowledged.", {"duplicate": True})
        sanitized_data = {key: data.get(key) for key in (
            "order_id", "client_order_id", "amount", "currency", "status",
            "environment", "payment_provider", "sandbox_mode", "utr",
        ) if key in data}
        if sequence <= payment.last_gateway_event_sequence:
            db.session.add(GatewayWebhookEvent(
                payment_id=payment.id,
                event_id=event_id,
                sequence=sequence,
                event_type=event_type,
                gateway_order_reference=order_id,
                payload={"event_id": event_id, "event_sequence": sequence,
                         "occurred_at": payload.get("occurred_at"), "event": event_type,
                         "data": sanitized_data},
                outcome="ignored_out_of_order",
                processed_at=datetime.now(timezone.utc),
            ))
            db.session.commit()
            return _success("Out-of-order webhook acknowledged without applying it.", {"ignored": True})

        event = GatewayWebhookEvent(
            payment_id=payment.id,
            event_id=event_id,
            sequence=sequence,
            event_type=event_type,
            gateway_order_reference=order_id,
            payload={"event_id": event_id, "event_sequence": sequence,
                     "occurred_at": payload.get("occurred_at"), "event": event_type,
                     "data": sanitized_data},
            outcome="received",
            processed_at=datetime.now(timezone.utc),
        )
        db.session.add(event)
        payment.last_gateway_event_sequence = sequence
        client = GatewayClient(profile)
        order = client.get_order(payment, order_id)
        if order["order_id"] != order_id or order["provider"] != data.get("payment_provider"):
            db.session.rollback()
            return _error("Gateway status response did not match the signed event.", 400)
        payment = apply_verified_order_status(payment, order)
        event.outcome = "status_verified"
        db.session.commit()
        return _success("Webhook processed.", {"payment_status": payment.status})
    except (GatewayError, PaymentIntegrationError):
        db.session.rollback()
        return _error("Gateway status verification is temporarily unavailable.", 503)
    except IntegrityError:
        db.session.rollback()
        duplicate = db.session.scalar(select(GatewayWebhookEvent).where(GatewayWebhookEvent.event_id == event_id))
        if duplicate is not None:
            return _success("Duplicate webhook acknowledged.", {"duplicate": True})
        return _error("Webhook event could not be recorded.", 503)
    except (SQLAlchemyError, PaymentStateError):
        db.session.rollback()
        logger.warning("Gateway webhook processing failed.")
        return _error("Webhook processing is temporarily unavailable.", 503)
