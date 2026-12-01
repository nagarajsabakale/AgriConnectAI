"""connect allocation payments to the reviewed farmer gateway merchant

Revision ID: 20261201_04
Revises: 20261201_03
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa


revision = "20261201_04"
down_revision = "20261201_03"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_farmer_payment_merchants_status", "farmer_payment_merchants", type_="check")
    op.execute("UPDATE farmer_payment_merchants SET status = 'PENDING_VERIFICATION' WHERE status = 'PENDING_REVIEW'")
    op.create_check_constraint(
        "ck_farmer_payment_merchants_status", "farmer_payment_merchants",
        "status IN ('PENDING_REVIEW', 'PENDING_VERIFICATION', 'ACTIVE', 'REJECTED', 'SUSPENDED')",
    )
    op.add_column("farmer_payment_merchants", sa.Column("ownership_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("farmer_payment_merchants", sa.Column("gateway_api_key_encrypted", sa.Text(), nullable=True))
    op.add_column("farmer_payment_merchants", sa.Column("gateway_api_secret_encrypted", sa.Text(), nullable=True))
    op.add_column("farmer_payment_merchants", sa.Column("gateway_webhook_secret_encrypted", sa.Text(), nullable=True))
    op.add_column("farmer_payment_merchants", sa.Column("gateway_key_fingerprint", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_farmer_payment_merchants_key_fingerprint", "farmer_payment_merchants", ["gateway_key_fingerprint"])

    op.add_column("payments", sa.Column("gateway_payment_url", sa.Text(), nullable=True))
    op.add_column("payments", sa.Column("gateway_payment_provider", sa.String(40), nullable=True))
    op.add_column("payments", sa.Column("gateway_sandbox_mode", sa.String(20), nullable=True))
    op.add_column("payments", sa.Column("gateway_create_attempted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("payments", sa.Column("last_gateway_event_sequence", sa.Integer(), server_default="0", nullable=False))

    op.create_table(
        "gateway_webhook_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("payment_id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.String(64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("gateway_order_reference", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("event_id", name="uq_gateway_webhook_events_event_id"),
    )
    op.create_index("ix_gateway_webhook_events_payment_received", "gateway_webhook_events", ["payment_id", "received_at"])
    op.create_index("ix_gateway_webhook_events_payment_sequence", "gateway_webhook_events", ["payment_id", "sequence"])


def downgrade():
    op.drop_index("ix_gateway_webhook_events_payment_received", table_name="gateway_webhook_events")
    op.drop_index("ix_gateway_webhook_events_payment_sequence", table_name="gateway_webhook_events")
    op.drop_table("gateway_webhook_events")
    op.drop_column("payments", "last_gateway_event_sequence")
    op.drop_column("payments", "gateway_create_attempted_at")
    op.drop_column("payments", "gateway_sandbox_mode")
    op.drop_column("payments", "gateway_payment_provider")
    op.drop_column("payments", "gateway_payment_url")
    op.drop_constraint("uq_farmer_payment_merchants_key_fingerprint", "farmer_payment_merchants", type_="unique")
    op.drop_column("farmer_payment_merchants", "gateway_key_fingerprint")
    op.drop_column("farmer_payment_merchants", "gateway_webhook_secret_encrypted")
    op.drop_column("farmer_payment_merchants", "gateway_api_secret_encrypted")
    op.drop_column("farmer_payment_merchants", "gateway_api_key_encrypted")
    op.drop_column("farmer_payment_merchants", "ownership_verified_at")
    op.drop_constraint("ck_farmer_payment_merchants_status", "farmer_payment_merchants", type_="check")
    op.execute("UPDATE farmer_payment_merchants SET status = 'PENDING_REVIEW' WHERE status = 'PENDING_VERIFICATION'")
    op.create_check_constraint(
        "ck_farmer_payment_merchants_status", "farmer_payment_merchants",
        "status IN ('PENDING_REVIEW', 'ACTIVE', 'REJECTED', 'SUSPENDED')",
    )
