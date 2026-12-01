"""add farmer merchant mapping and allocation-linked payment foundation

Revision ID: 20261201_03
Revises: 20261201_02
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa


revision = "20261201_03"
down_revision = "20261201_02"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_allocations_payment_parties", "trade_allocations", ["id", "buyer_id", "farmer_id"]
    )
    op.create_table(
        "farmer_payment_merchants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farmer_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("gateway_merchant_reference", sa.String(64), nullable=False, unique=True),
        sa.Column("status", sa.String(20), server_default="PENDING_REVIEW", nullable=False),
        sa.Column("environment", sa.String(10), server_default="SANDBOX", nullable=False),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING_REVIEW', 'ACTIVE', 'REJECTED', 'SUSPENDED')",
            name="ck_farmer_payment_merchants_status",
        ),
        sa.CheckConstraint(
            "environment IN ('SANDBOX', 'LIVE')", name="ck_farmer_payment_merchants_environment"
        ),
        sa.ForeignKeyConstraint(["farmer_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("allocation_id", sa.Integer(), nullable=False),
        sa.Column("buyer_id", sa.Integer(), nullable=False),
        sa.Column("farmer_id", sa.Integer(), nullable=False),
        sa.Column("expected_amount", sa.Numeric(24, 2), nullable=False),
        sa.Column("currency", sa.String(3), server_default="INR", nullable=False),
        sa.Column("gateway_merchant_reference", sa.String(64), nullable=False),
        sa.Column("gateway_order_reference", sa.String(64), nullable=True),
        sa.Column("client_order_id", sa.String(64), nullable=False),
        sa.Column("gateway_environment", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), server_default="CREATED", nullable=False),
        sa.Column("gateway_status", sa.String(40), nullable=True),
        sa.Column("provider_transaction_reference", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('CREATED', 'PENDING', 'PAID', 'FAILED', 'EXPIRED', 'UNDER_REVIEW', 'REFUND_PENDING', 'REFUNDED')",
            name="ck_payments_status",
        ),
        sa.CheckConstraint("gateway_environment IN ('SANDBOX', 'LIVE')", name="ck_payments_environment"),
        sa.CheckConstraint("expected_amount > 0", name="ck_payments_amount_positive"),
        sa.CheckConstraint("currency = 'INR'", name="ck_payments_currency_inr"),
        sa.ForeignKeyConstraint(
            ["allocation_id", "buyer_id", "farmer_id"],
            ["trade_allocations.id", "trade_allocations.buyer_id", "trade_allocations.farmer_id"],
            ondelete="RESTRICT", name="fk_payments_allocation_parties",
        ),
        sa.ForeignKeyConstraint(["buyer_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["farmer_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("allocation_id", name="uq_payments_allocation"),
        sa.UniqueConstraint("client_order_id", name="uq_payments_client_order_id"),
        sa.UniqueConstraint("gateway_order_reference", name="uq_payments_gateway_order_reference"),
    )
    op.create_index("ix_payments_buyer_created", "payments", ["buyer_id", "created_at"])
    op.create_index("ix_payments_farmer_created", "payments", ["farmer_id", "created_at"])


def downgrade():
    op.drop_index("ix_payments_farmer_created", table_name="payments")
    op.drop_index("ix_payments_buyer_created", table_name="payments")
    op.drop_table("payments")
    op.drop_table("farmer_payment_merchants")
    op.drop_constraint("uq_allocations_payment_parties", "trade_allocations", type_="unique")
