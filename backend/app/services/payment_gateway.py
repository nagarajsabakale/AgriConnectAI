"""Allocation payment orchestration and gateway status verification."""

import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from ..extensions import db
from ..models import FarmerPaymentMerchant, Payment
from .gateway_client import GatewayClient, GatewayError, GatewayNotFound, GatewayUnavailable
from .payments import PaymentStateError, VerifiedPaymentEvidence, transition_payment

logger = logging.getLogger(__name__)


class PaymentIntegrationError(RuntimeError):
    def __init__(self, message, status_code=503):
        super().__init__(message)
        self.status_code = status_code


def _profile_for_payment(payment):
    profile = db.session.scalar(select(FarmerPaymentMerchant).where(
        FarmerPaymentMerchant.farmer_id == payment.farmer_id
    ))
    if (profile is None or profile.gateway_merchant_reference != payment.gateway_merchant_reference
            or profile.environment != payment.gateway_environment or not profile.credentials_configured):
        raise PaymentIntegrationError("The farmer's reviewed gateway merchant configuration is unavailable.", 409)
    return profile


def _attach_gateway_order(payment, order):
    if order["authenticated_merchant_reference"] != payment.gateway_merchant_reference:
        raise PaymentIntegrationError("Gateway merchant identity did not match this farmer's payment.")
    if payment.gateway_order_reference and payment.gateway_order_reference != order["order_id"]:
        raise PaymentIntegrationError("Gateway returned a different order for this allocation.")
    payment.gateway_order_reference = order["order_id"]
    payment.gateway_payment_url = order["payment_url"]
    payment.gateway_payment_provider = order["provider"]
    payment.gateway_sandbox_mode = order["sandbox_mode"]
    payment.gateway_status = order["status"][:40]
    if payment.status == "CREATED":
        transition_payment(payment, "PENDING", gateway_status=order["status"])
    db.session.commit()
    return payment


def initiate_or_reconcile(payment_id):
    """Create exactly one gateway order or reconcile an uncertain prior attempt."""
    payment = db.session.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None:
        raise PaymentIntegrationError("Payment record was not found.", 404)
    profile = _profile_for_payment(payment)
    client = GatewayClient(profile)

    if payment.gateway_order_reference and payment.gateway_payment_url:
        return payment

    if payment.gateway_create_attempted_at is not None:
        db.session.commit()
        try:
            return _attach_gateway_order(payment, client.get_order(payment, payment.client_order_id))
        except GatewayNotFound:
            raise PaymentIntegrationError(
                "The gateway has not confirmed the earlier order request. Payment is under review; do not retry checkout.", 503
            ) from None
        except GatewayError:
            raise PaymentIntegrationError("The gateway order is still being reconciled. Please refresh later.", 503) from None

    try:
        account = client.list_provider_accounts()
    except GatewayError as exc:
        db.session.rollback()
        raise PaymentIntegrationError(str(exc), 503) from None

    payment.gateway_create_attempted_at = datetime.now(timezone.utc)
    if payment.status == "CREATED":
        transition_payment(payment, "PENDING", gateway_status="order_creation_started")
    db.session.commit()

    try:
        order = client.create_order(payment, account)
        return _attach_gateway_order(payment, order)
    except GatewayError:
        # The gateway may have accepted the POST even when the response was lost.
        # Look up by the stable client order ID. Never POST a second order.
        try:
            order = client.get_order(payment, payment.client_order_id)
            return _attach_gateway_order(payment, order)
        except GatewayError:
            db.session.rollback()
            _mark_under_review(payment_id, "order_creation_unconfirmed")
            raise PaymentIntegrationError(
                "Gateway order creation could not be confirmed. Payment is under review; no second order was created.", 503
            ) from None


def _mark_under_review(payment_id, gateway_status):
    payment = db.session.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None or payment.status == "PAID":
        db.session.rollback()
        return
    if payment.status in {"CREATED", "PENDING"}:
        transition_payment(payment, "UNDER_REVIEW", gateway_status=gateway_status)
    db.session.commit()


def verify_payment_status(payment_id):
    payment = db.session.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None:
        raise PaymentIntegrationError("Payment record was not found.", 404)
    if payment.status == "PAID":
        return payment
    if not payment.gateway_create_attempted_at:
        raise PaymentIntegrationError("No gateway order has been initiated for this allocation.", 409)

    profile = _profile_for_payment(payment)
    client = GatewayClient(profile)
    try:
        order = client.get_order(payment, payment.gateway_order_reference or payment.client_order_id)
    except GatewayNotFound:
        db.session.rollback()
        _mark_under_review(payment_id, "gateway_order_not_found")
        raise PaymentIntegrationError("Gateway has not confirmed this order yet. Please refresh later.", 503) from None
    except GatewayError as exc:
        db.session.rollback()
        raise PaymentIntegrationError(str(exc), 503) from None

    try:
        apply_verified_order_status(payment, order)
        db.session.commit()
    except (PaymentStateError, PaymentIntegrationError):
        db.session.rollback()
        raise
    return payment


def apply_verified_order_status(payment, order):
    """Apply a previously authenticated and fully validated order-status response."""
    if payment.gateway_order_reference and order["order_id"] != payment.gateway_order_reference:
        raise PaymentIntegrationError("Gateway order identity did not match this payment.")
    if order["authenticated_merchant_reference"] != payment.gateway_merchant_reference:
        raise PaymentIntegrationError("Gateway merchant identity did not match this payment.")
    payment.gateway_order_reference = order["order_id"]
    payment.gateway_payment_url = payment.gateway_payment_url or order["payment_url"]
    payment.gateway_payment_provider = order["provider"]
    payment.gateway_sandbox_mode = order["sandbox_mode"]
    gateway_status = order["status"]
    target = {"paid": "PAID", "failed": "FAILED", "expired": "EXPIRED", "review": "UNDER_REVIEW", "pending": "PENDING"}[gateway_status]
    if target == "PAID":
        reference = order.get("utr")
        if not reference:
            raise PaymentIntegrationError("Gateway reported payment without a transaction reference.")
        evidence = VerifiedPaymentEvidence(
            payment_id=payment.id,
            gateway_merchant_reference=payment.gateway_merchant_reference,
            gateway_order_reference=order["order_id"],
            client_order_id=payment.client_order_id,
            amount=Decimal(order["amount"]),
            currency=order["currency"],
            environment=payment.gateway_environment,
            provider=order["provider"],
            gateway_status=gateway_status,
            transaction_reference=reference,
        )
        if payment.status != "PAID":
            transition_payment(payment, "PAID", evidence=evidence)
    elif target != payment.status and target in {"FAILED", "EXPIRED", "UNDER_REVIEW"}:
        transition_payment(payment, target, gateway_status=gateway_status)
    elif payment.status == "CREATED" and target == "PENDING":
        transition_payment(payment, "PENDING", gateway_status=gateway_status)
    elif payment.status == target:
        payment.gateway_status = gateway_status
    return payment
