"""add append-only reward ledger

Revision ID: 20261201_02
Revises: 20261201_01
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa


revision = "20261201_02"
down_revision = "20261201_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "reward_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(240), nullable=False),
        sa.Column("reference_type", sa.String(32)),
        sa.Column("reference_id", sa.Integer()),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "(transaction_type = 'EARN' AND points > 0) OR "
            "(transaction_type = 'REDEEM' AND points < 0)",
            name="ck_reward_transactions_type_sign",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("idempotency_key", name="uq_reward_transactions_idempotency"),
    )
    op.create_index(
        "ix_reward_transactions_user_created", "reward_transactions",
        ["user_id", "created_at", "id"],
    )
    op.execute("""
        CREATE FUNCTION prevent_reward_transaction_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'reward transactions are append-only';
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER reward_transactions_append_only
        BEFORE UPDATE OR DELETE ON reward_transactions
        FOR EACH ROW EXECUTE FUNCTION prevent_reward_transaction_mutation();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS reward_transactions_append_only ON reward_transactions")
    op.execute("DROP FUNCTION IF EXISTS prevent_reward_transaction_mutation()")
    op.drop_index("ix_reward_transactions_user_created", table_name="reward_transactions")
    op.drop_table("reward_transactions")
