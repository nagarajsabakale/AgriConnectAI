"""SQLAlchemy models."""

import re
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Numeric, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db

VALID_ROLES = {"FARMER", "BUYER", "ADMIN"}
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_PATTERN = re.compile(r"^[0-9]{10}$")


class User(db.Model):
    """Platform account shared by farmer, buyer, and administrator roles."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('FARMER', 'BUYER', 'ADMIN')", name="ck_users_role"),
        Index("ix_users_role", "role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(db.String(120), nullable=False)
    email: Mapped[str] = mapped_column(db.String(254), nullable=False, unique=True, index=True)
    phone: Mapped[str] = mapped_column(db.String(10), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(db.String(255), nullable=False)
    role: Mapped[str] = mapped_column(db.String(10), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )
    profile_photo_filename: Mapped[str | None] = mapped_column(db.String(40), nullable=True)
    auth_version: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    bids: Mapped[list["Bid"]] = relationship(back_populates="buyer")
    allocations_as_farmer: Mapped[list["TradeAllocation"]] = relationship(
        back_populates="farmer", foreign_keys="TradeAllocation.farmer_id"
    )
    allocations_as_buyer: Mapped[list["TradeAllocation"]] = relationship(
        back_populates="buyer", foreign_keys="TradeAllocation.buyer_id"
    )
    payment_merchant_profile: Mapped["FarmerPaymentMerchant | None"] = relationship(
        back_populates="farmer", uselist=False,
        foreign_keys="FarmerPaymentMerchant.farmer_id",
    )
    payments_as_buyer: Mapped[list["Payment"]] = relationship(
        back_populates="buyer", foreign_keys="Payment.buyer_id"
    )
    payments_as_farmer: Mapped[list["Payment"]] = relationship(
        back_populates="farmer", foreign_keys="Payment.farmer_id"
    )

    @staticmethod
    def hash_password(password: str) -> str:
        return generate_password_hash(password)

    def verify_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def to_safe_dict(self) -> dict:
        return {
            "id": self.id,
            "full_name": self.full_name,
            "email": self.email,
            "phone": self.phone,
            "role": self.role,
            "is_active": self.is_active,
            "profile_photo_url": "/api/auth/profile/photo" if self.profile_photo_filename else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PasswordResetAttempt(db.Model):
    """Single-use password-reset token or non-enumerable request-rate record."""

    __tablename__ = "password_reset_attempts"
    __table_args__ = (
        Index("ix_password_reset_ip_requested", "ip_fingerprint", "requested_at"),
        Index("ix_password_reset_user_requested", "user_id", "requested_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    token_hash: Mapped[str | None] = mapped_column(db.String(64), nullable=True, unique=True)
    ip_fingerprint: Mapped[str] = mapped_column(db.String(64), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)


class CropListing(db.Model):
    """A farmer-owned crop offer, ready for later marketplace and bid features."""

    __tablename__ = "crop_listings"
    __table_args__ = (
        CheckConstraint("total_quantity > 0", name="ck_crop_listings_total_positive"),
        CheckConstraint("accepted_quantity >= 0", name="ck_crop_listings_accepted_nonnegative"),
        CheckConstraint("remaining_quantity >= 0", name="ck_crop_listings_remaining_nonnegative"),
        CheckConstraint("accepted_quantity <= total_quantity", name="ck_crop_listings_accepted_lte_total"),
        CheckConstraint("accepted_quantity + remaining_quantity = total_quantity", name="ck_crop_listings_quantity_balance"),
        CheckConstraint("expected_price > 0", name="ck_crop_listings_expected_price_positive"),
        CheckConstraint("minimum_price > 0", name="ck_crop_listings_minimum_price_positive"),
        CheckConstraint("minimum_price <= expected_price", name="ck_crop_listings_minimum_lte_expected"),
        CheckConstraint("quantity_unit IN ('kg', 'g', 'quintal', 'ton', 'piece')", name="ck_crop_listings_quantity_unit"),
        CheckConstraint("status IN ('OPEN', 'PARTIALLY_SOLD', 'EXPIRED', 'SOLD_OUT', 'CANCELLED')", name="ck_crop_listings_status"),
        Index("ix_crop_listings_farmer_created", "farmer_id", "created_at"),
        Index("ix_crop_listings_status_expiry", "status", "expiry_time"),
    )
    bids: Mapped[list["Bid"]] = relationship(back_populates="listing")
    allocations: Mapped[list["TradeAllocation"]] = relationship(back_populates="listing")

    id: Mapped[int] = mapped_column(primary_key=True)
    farmer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    crop_name: Mapped[str] = mapped_column(db.String(100), nullable=False)
    variety: Mapped[str | None] = mapped_column(db.String(100), nullable=True)
    description: Mapped[str | None] = mapped_column(db.Text, nullable=True)
    image_filename: Mapped[str | None] = mapped_column(db.String(80), nullable=True)
    total_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    accepted_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 3), nullable=False, default=0, server_default="0"
    )
    remaining_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    quantity_unit: Mapped[str] = mapped_column(db.String(16), nullable=False)
    quality_grade: Mapped[str | None] = mapped_column(db.String(40), nullable=True)
    harvest_date: Mapped[date | None] = mapped_column(db.Date, nullable=True)
    expected_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    minimum_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    location: Mapped[str] = mapped_column(db.String(160), nullable=False)
    status: Mapped[str] = mapped_column(
        db.String(20), nullable=False, default="OPEN", server_default="OPEN"
    )
    expiry_time: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


BID_STATUSES = {"ACTIVE", "ACCEPTED", "REJECTED", "WITHDRAWN", "SUPERSEDED", "EXPIRED", "CANCELLED"}


class Bid(db.Model):
    """A buyer's price and quantity offer for a crop listing."""

    __tablename__ = "bids"
    __table_args__ = (
        CheckConstraint("bid_price > 0", name="ck_bids_price_positive"),
        CheckConstraint("requested_quantity > 0", name="ck_bids_quantity_positive"),
        CheckConstraint(
            "status IN ('ACTIVE', 'ACCEPTED', 'REJECTED', 'WITHDRAWN', 'SUPERSEDED', 'EXPIRED', 'CANCELLED')",
            name="ck_bids_status",
        ),
        Index("ix_bids_listing_created", "listing_id", "created_at"),
        Index("ix_bids_buyer_created", "buyer_id", "created_at"),
        Index(
            "uq_bids_active_buyer_listing",
            "listing_id",
            "buyer_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("crop_listings.id", ondelete="RESTRICT"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    bid_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    requested_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    status: Mapped[str] = mapped_column(db.String(20), nullable=False, default="ACTIVE", server_default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    listing: Mapped["CropListing"] = relationship(back_populates="bids")
    buyer: Mapped["User"] = relationship(back_populates="bids")
    history: Mapped[list["BidHistory"]] = relationship(back_populates="bid")
    allocation: Mapped["TradeAllocation | None"] = relationship(back_populates="bid", uselist=False)


class BidHistory(db.Model):
    """Immutable record of a buyer revising an active bid."""

    __tablename__ = "bid_history"
    __table_args__ = (
        CheckConstraint("previous_price > 0 AND revised_price > 0", name="ck_bid_history_prices_positive"),
        CheckConstraint(
            "previous_quantity > 0 AND revised_quantity > 0",
            name="ck_bid_history_quantities_positive",
        ),
        Index("ix_bid_history_bid_created", "bid_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bid_id: Mapped[int] = mapped_column(ForeignKey("bids.id", ondelete="RESTRICT"), nullable=False)
    previous_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    revised_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    previous_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    revised_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    bid: Mapped["Bid"] = relationship(back_populates="history")


class TradeAllocation(db.Model):
    """An accepted quantity allocation. This is not a payment record."""

    __tablename__ = "trade_allocations"
    __table_args__ = (
        CheckConstraint("accepted_quantity > 0", name="ck_allocations_quantity_positive"),
        CheckConstraint("price_per_unit > 0", name="ck_allocations_price_positive"),
        CheckConstraint("total_amount >= 0", name="ck_allocations_total_nonnegative"),
        CheckConstraint("status IN ('ACTIVE', 'CANCELLED')", name="ck_allocations_status"),
        UniqueConstraint("id", "buyer_id", "farmer_id", name="uq_allocations_payment_parties"),
        Index("ix_allocations_listing_created", "listing_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("crop_listings.id", ondelete="RESTRICT"), nullable=False
    )
    bid_id: Mapped[int] = mapped_column(
        ForeignKey("bids.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    farmer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    accepted_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    price_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(24, 2), nullable=False)
    status: Mapped[str] = mapped_column(db.String(16), nullable=False, default="ACTIVE", server_default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    listing: Mapped["CropListing"] = relationship(back_populates="allocations")
    bid: Mapped["Bid"] = relationship(back_populates="allocation")
    events: Mapped[list["TradeAllocationEvent"]] = relationship(back_populates="allocation")
    buyer: Mapped["User"] = relationship(back_populates="allocations_as_buyer", foreign_keys=[buyer_id])
    farmer: Mapped["User"] = relationship(back_populates="allocations_as_farmer", foreign_keys=[farmer_id])


class TradeAllocationEvent(db.Model):
    """Audit event for allocation lifecycle changes; entries are not exposed for mutation."""

    __tablename__ = "trade_allocation_events"
    __table_args__ = (
        CheckConstraint("event_type = 'CANCELLED'", name="ck_allocation_events_type"),
        CheckConstraint("accepted_quantity > 0", name="ck_allocation_events_quantity_positive"),
        CheckConstraint("remaining_quantity_after >= 0", name="ck_allocation_events_remaining_nonnegative"),
        UniqueConstraint("allocation_id", "event_type", name="uq_allocation_event_once"),
        Index("ix_allocation_events_allocation_created", "allocation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    allocation_id: Mapped[int] = mapped_column(
        ForeignKey("trade_allocations.id", ondelete="RESTRICT"), nullable=False
    )
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    event_type: Mapped[str] = mapped_column(db.String(16), nullable=False)
    reason: Mapped[str] = mapped_column(db.String(500), nullable=False)
    accepted_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    remaining_quantity_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    allocation: Mapped["TradeAllocation"] = relationship(back_populates="events")


PAYMENT_STATUSES = {
    "CREATED", "PENDING", "PAID", "FAILED", "EXPIRED", "UNDER_REVIEW",
    "REFUND_PENDING", "REFUNDED",
}


class FarmerPaymentMerchant(db.Model):
    """Admin-reviewed mapping to one independently provisioned gateway merchant."""

    __tablename__ = "farmer_payment_merchants"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_REVIEW', 'PENDING_VERIFICATION', 'ACTIVE', 'REJECTED', 'SUSPENDED')",
            name="ck_farmer_payment_merchants_status",
        ),
        CheckConstraint("environment IN ('SANDBOX', 'LIVE')", name="ck_farmer_payment_merchants_environment"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farmer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, unique=True)
    gateway_merchant_reference: Mapped[str] = mapped_column(db.String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(db.String(20), nullable=False, default="PENDING_VERIFICATION", server_default="PENDING_VERIFICATION")
    environment: Mapped[str] = mapped_column(db.String(10), nullable=False, default="SANDBOX", server_default="SANDBOX")
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    ownership_verified_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)
    gateway_api_key_encrypted: Mapped[str | None] = mapped_column(db.Text, nullable=True)
    gateway_api_secret_encrypted: Mapped[str | None] = mapped_column(db.Text, nullable=True)
    gateway_webhook_secret_encrypted: Mapped[str | None] = mapped_column(db.Text, nullable=True)
    gateway_key_fingerprint: Mapped[str | None] = mapped_column(db.String(64), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    @property
    def credentials_configured(self) -> bool:
        return bool(self.gateway_api_key_encrypted and self.gateway_api_secret_encrypted)

    def gateway_credentials(self) -> dict[str, str]:
        """Decrypt credentials only for server-side gateway calls."""
        if not self.credentials_configured:
            raise ValueError("Gateway merchant credentials are not configured.")
        from ..services.gateway_crypto import decrypt_credential

        return {
            "api_key": decrypt_credential(self.gateway_api_key_encrypted),
            "api_secret": decrypt_credential(self.gateway_api_secret_encrypted),
            "webhook_secret": decrypt_credential(self.gateway_webhook_secret_encrypted)
            if self.gateway_webhook_secret_encrypted else decrypt_credential(self.gateway_api_secret_encrypted),
        }

    farmer: Mapped["User"] = relationship(back_populates="payment_merchant_profile", foreign_keys=[farmer_id])
    reviewer: Mapped["User | None"] = relationship(foreign_keys=[reviewed_by])


class Payment(db.Model):
    """Allocation-linked payment state; it does not imply crop delivery."""

    __tablename__ = "payments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["allocation_id", "buyer_id", "farmer_id"],
            ["trade_allocations.id", "trade_allocations.buyer_id", "trade_allocations.farmer_id"],
            ondelete="RESTRICT", name="fk_payments_allocation_parties",
        ),
        CheckConstraint(
            "status IN ('CREATED', 'PENDING', 'PAID', 'FAILED', 'EXPIRED', 'UNDER_REVIEW', 'REFUND_PENDING', 'REFUNDED')",
            name="ck_payments_status",
        ),
        CheckConstraint("gateway_environment IN ('SANDBOX', 'LIVE')", name="ck_payments_environment"),
        CheckConstraint("expected_amount > 0", name="ck_payments_amount_positive"),
        CheckConstraint("currency = 'INR'", name="ck_payments_currency_inr"),
        UniqueConstraint("allocation_id", name="uq_payments_allocation"),
        UniqueConstraint("client_order_id", name="uq_payments_client_order_id"),
        UniqueConstraint("gateway_order_reference", name="uq_payments_gateway_order_reference"),
        Index("ix_payments_buyer_created", "buyer_id", "created_at"),
        Index("ix_payments_farmer_created", "farmer_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    allocation_id: Mapped[int] = mapped_column(db.Integer, nullable=False)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    farmer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    expected_amount: Mapped[Decimal] = mapped_column(Numeric(24, 2), nullable=False)
    currency: Mapped[str] = mapped_column(db.String(3), nullable=False, default="INR", server_default="INR")
    gateway_merchant_reference: Mapped[str] = mapped_column(db.String(64), nullable=False)
    gateway_order_reference: Mapped[str | None] = mapped_column(db.String(64), nullable=True)
    client_order_id: Mapped[str] = mapped_column(db.String(64), nullable=False)
    gateway_environment: Mapped[str] = mapped_column(db.String(10), nullable=False)
    status: Mapped[str] = mapped_column(db.String(20), nullable=False, default="CREATED", server_default="CREATED")
    gateway_status: Mapped[str | None] = mapped_column(db.String(40), nullable=True)
    provider_transaction_reference: Mapped[str | None] = mapped_column(db.String(100), nullable=True)
    gateway_payment_url: Mapped[str | None] = mapped_column(db.Text, nullable=True)
    gateway_payment_provider: Mapped[str | None] = mapped_column(db.String(40), nullable=True)
    gateway_sandbox_mode: Mapped[str | None] = mapped_column(db.String(20), nullable=True)
    gateway_create_attempted_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)
    last_gateway_event_sequence: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    paid_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)

    allocation: Mapped["TradeAllocation"] = relationship(viewonly=True)
    buyer: Mapped["User"] = relationship(back_populates="payments_as_buyer", foreign_keys=[buyer_id])
    farmer: Mapped["User"] = relationship(back_populates="payments_as_farmer", foreign_keys=[farmer_id])


class Invoice(db.Model):
    """Immutable final invoice snapshot issued only for verified paid transactions."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("payment_id", name="uq_invoices_payment_id"),
        UniqueConstraint("invoice_number", name="uq_invoices_invoice_number"),
        Index("ix_invoices_issued_at", "issued_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False)
    invoice_number: Mapped[str] = mapped_column(db.String(40), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False)
    snapshot: Mapped[dict] = mapped_column(db.JSON, nullable=False)
    payment: Mapped["Payment"] = relationship()


class GatewayWebhookEvent(db.Model):
    """Deduplicated, non-secret metadata for a gateway webhook delivery."""

    __tablename__ = "gateway_webhook_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_gateway_webhook_events_event_id"),
        Index("ix_gateway_webhook_events_payment_received", "payment_id", "received_at"),
        Index("ix_gateway_webhook_events_payment_sequence", "payment_id", "sequence"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False)
    event_id: Mapped[str] = mapped_column(db.String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(db.Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(db.String(64), nullable=False)
    gateway_order_reference: Mapped[str] = mapped_column(db.String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(db.JSON, nullable=False)
    outcome: Mapped[str] = mapped_column(db.String(40), nullable=False)
    received_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)

    payment: Mapped["Payment"] = relationship()


class MarketPriceObservation(db.Model):
    """One attributed daily wholesale price observation from an official source."""

    __tablename__ = "market_price_observations"
    __table_args__ = (
        CheckConstraint("min_price >= 0 AND max_price >= min_price AND modal_price >= 0", name="ck_market_price_range"),
        UniqueConstraint("source", "source_record_key", name="uq_market_price_source_record"),
        Index("ix_market_price_commodity_date", "commodity_normalized", "arrival_date"),
        Index("ix_market_price_state_district", "state_normalized", "district_normalized"),
        Index("ix_market_price_market_date", "market_normalized", "arrival_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    commodity: Mapped[str] = mapped_column(db.String(120), nullable=False)
    commodity_normalized: Mapped[str] = mapped_column(db.String(120), nullable=False)
    variety: Mapped[str | None] = mapped_column(db.String(120), nullable=True)
    state: Mapped[str] = mapped_column(db.String(120), nullable=False)
    state_normalized: Mapped[str] = mapped_column(db.String(120), nullable=False)
    district: Mapped[str] = mapped_column(db.String(120), nullable=False)
    district_normalized: Mapped[str] = mapped_column(db.String(120), nullable=False)
    market: Mapped[str] = mapped_column(db.String(160), nullable=False)
    market_normalized: Mapped[str] = mapped_column(db.String(160), nullable=False)
    arrival_date: Mapped[date] = mapped_column(db.Date, nullable=False)
    min_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    max_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    modal_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    unit: Mapped[str] = mapped_column(db.String(32), nullable=False, default="₹/quintal")
    source_unit: Mapped[str] = mapped_column(db.String(64), nullable=False)
    source: Mapped[str] = mapped_column(db.String(80), nullable=False)
    source_record_key: Mapped[str] = mapped_column(db.String(64), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False)
    raw_record: Mapped[dict] = mapped_column(db.JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


class MarketSyncState(db.Model):
    """Singleton-like status row for the most recent controlled sync attempt."""

    __tablename__ = "market_sync_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(db.String(20), nullable=False)
    last_attempt_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(db.String(240), nullable=True)
    records_upserted: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default="0")


class RewardTransaction(db.Model):
    """Append-only auditable reward credit/debit; points are internal demo credits."""

    __tablename__ = "reward_transactions"
    __table_args__ = (
        CheckConstraint(
            "(transaction_type = 'EARN' AND points > 0) OR "
            "(transaction_type = 'REDEEM' AND points < 0)",
            name="ck_reward_transactions_type_sign",
        ),
        UniqueConstraint("idempotency_key", name="uq_reward_transactions_idempotency"),
        Index("ix_reward_transactions_user_created", "user_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    points: Mapped[int] = mapped_column(db.Integer, nullable=False)
    transaction_type: Mapped[str] = mapped_column(db.String(10), nullable=False)
    reason: Mapped[str] = mapped_column(db.String(240), nullable=False)
    reference_type: Mapped[str | None] = mapped_column(db.String(32), nullable=True)
    reference_id: Mapped[int | None] = mapped_column(db.Integer, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(db.String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
