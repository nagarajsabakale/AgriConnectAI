"""add auditable allocation cancellation state

Revision ID: 20261201_07
Revises: 20261201_06
Create Date: 2026-12-01

"""
from alembic import op
import sqlalchemy as sa


revision = "20261201_07"
down_revision = "20261201_06"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bids") as batch_op:
        batch_op.drop_constraint("ck_bids_status", type_="check")
        batch_op.create_check_constraint(
            "ck_bids_status",
            "status IN ('ACTIVE', 'ACCEPTED', 'REJECTED', 'WITHDRAWN', 'SUPERSEDED', 'EXPIRED', 'CANCELLED')",
        )
    with op.batch_alter_table("trade_allocations") as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=16), server_default="ACTIVE", nullable=False))
        batch_op.create_check_constraint("ck_allocations_status", "status IN ('ACTIVE', 'CANCELLED')")
    op.create_table(
        "trade_allocation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("allocation_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("accepted_quantity", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("remaining_quantity_after", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("event_type = 'CANCELLED'", name="ck_allocation_events_type"),
        sa.CheckConstraint("accepted_quantity > 0", name="ck_allocation_events_quantity_positive"),
        sa.CheckConstraint("remaining_quantity_after >= 0", name="ck_allocation_events_remaining_nonnegative"),
        sa.ForeignKeyConstraint(["allocation_id"], ["trade_allocations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("allocation_id", "event_type", name="uq_allocation_event_once"),
    )
    op.create_index(
        "ix_allocation_events_allocation_created",
        "trade_allocation_events", ["allocation_id", "created_at"], unique=False,
    )


def downgrade():
    op.drop_index("ix_allocation_events_allocation_created", table_name="trade_allocation_events")
    op.drop_table("trade_allocation_events")
    with op.batch_alter_table("trade_allocations") as batch_op:
        batch_op.drop_constraint("ck_allocations_status", type_="check")
        batch_op.drop_column("status")
    with op.batch_alter_table("bids") as batch_op:
        batch_op.drop_constraint("ck_bids_status", type_="check")
        batch_op.create_check_constraint(
            "ck_bids_status",
            "status IN ('ACTIVE', 'ACCEPTED', 'REJECTED', 'WITHDRAWN', 'SUPERSEDED', 'EXPIRED')",
        )
