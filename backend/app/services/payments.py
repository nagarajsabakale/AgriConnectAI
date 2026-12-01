"""Payment foundation rules. Provider requests and webhook processing are deferred."""

from datetime import datetime, timezone
from dataclasses import dataclass
from decimal import Decimal

PAYMENT_TRANSITIONS = {
    "CREATED": {"PENDING", "FAILED", "EXPIRED", "UNDER_REVIEW"},
    "PENDING": {"PAID", "FAILED", "EXPIRED", "UNDER_REVIEW"},
    "UNDER_REVIEW": {"PAID", "FAILED", "EXPIRED"},
    "PAID": {"REFUND_PENDING"},
    "REFUND_PENDING": {"PAID", "REFUNDED"},
    "FAILED": set(),
    "EXPIRED": set(),
    "REFUNDED": set(),
}


class PaymentStateError(ValueError):
    """Raised when a payment state transition is not permitted."""


@dataclass(frozen=True)
class VerifiedPaymentEvidence:
    """Normalized evidence constructed only after trusted server-side verification."""

    payment_id: int
    gateway_merchant_reference: str
    gateway_order_reference: str
    client_order_id: str
    amount: Decimal
    currency: str
    environment: str
    provider: str
    gateway_status: str
    transaction_reference: str


def transition_payment(payment, new_status: str, *, evidence: VerifiedPaymentEvidence | None = None,
                       gateway_status: str | None = None):
    """Apply a server-side status transition; never trust client success claims."""
    if new_status not in PAYMENT_TRANSITIONS.get(payment.status, set()):
        raise PaymentStateError(f"Cannot transition payment from {payment.status} to {new_status}.")
    if new_status == "PAID":
        expected = (
            payment.id,
            payment.gateway_merchant_reference,
            payment.gateway_order_reference,
            payment.client_order_id,
            Decimal(payment.expected_amount),
            payment.currency,
            payment.gateway_environment,
        )
        actual = None if evidence is None else (
            evidence.payment_id,
            evidence.gateway_merchant_reference,
            evidence.gateway_order_reference,
            evidence.client_order_id,
            Decimal(evidence.amount),
            evidence.currency,
            evidence.environment,
        )
        if (evidence is None or expected != actual
            or evidence.provider not in {"paytm_pg", "phonepe_pg"}
            or payment.gateway_sandbox_mode == "simulator"
            or not evidence.gateway_status or not evidence.transaction_reference):
            raise PaymentStateError("Matching verified official-provider evidence is required to mark a payment paid.")
        payment.gateway_status = evidence.gateway_status[:40]
        payment.provider_transaction_reference = evidence.transaction_reference[:100]
        payment.gateway_payment_provider = evidence.provider
    payment.status = new_status
    if gateway_status is not None:
        payment.gateway_status = gateway_status[:40]
    if new_status == "PAID":
        payment.paid_at = datetime.now(timezone.utc)
        from .invoices import ensure_paid_invoice

        ensure_paid_invoice(payment)
    return payment
