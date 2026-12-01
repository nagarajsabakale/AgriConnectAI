"""add attributed agricultural market price observations

Revision ID: 20261201_01
Revises: 0d3d05f60a57
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

revision = "20261201_01"
down_revision = "0d3d05f60a57"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "market_price_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("commodity", sa.String(120), nullable=False),
        sa.Column("commodity_normalized", sa.String(120), nullable=False),
        sa.Column("variety", sa.String(120)),
        sa.Column("state", sa.String(120), nullable=False),
        sa.Column("state_normalized", sa.String(120), nullable=False),
        sa.Column("district", sa.String(120), nullable=False),
        sa.Column("district_normalized", sa.String(120), nullable=False),
        sa.Column("market", sa.String(160), nullable=False),
        sa.Column("market_normalized", sa.String(160), nullable=False),
        sa.Column("arrival_date", sa.Date(), nullable=False),
        sa.Column("min_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("max_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("modal_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("unit", sa.String(32), nullable=False, server_default="₹/quintal"),
        sa.Column("source_unit", sa.String(64), nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("source_record_key", sa.String(64), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_record", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("min_price >= 0 AND max_price >= min_price AND modal_price >= 0", name="ck_market_price_range"),
        sa.UniqueConstraint("source", "source_record_key", name="uq_market_price_source_record"),
    )
    op.create_index("ix_market_price_commodity_date", "market_price_observations", ["commodity_normalized", "arrival_date"])
    op.create_index("ix_market_price_state_district", "market_price_observations", ["state_normalized", "district_normalized"])
    op.create_index("ix_market_price_market_date", "market_price_observations", ["market_normalized", "arrival_date"])
    op.create_table(
        "market_sync_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("error_message", sa.String(240)),
        sa.Column("records_upserted", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_table("market_sync_state")
    op.drop_index("ix_market_price_market_date", table_name="market_price_observations")
    op.drop_index("ix_market_price_state_district", table_name="market_price_observations")
    op.drop_index("ix_market_price_commodity_date", table_name="market_price_observations")
    op.drop_table("market_price_observations")
