"""Add immutable invoice snapshots for gateway-verified payments.

Revision ID: 20261201_05
Revises: 20261201_04
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa


revision = "20261201_05"
down_revision = "20261201_04"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("payment_id", sa.Integer(), nullable=False),
        sa.Column("invoice_number", sa.String(length=40), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("payment_id", name="uq_invoices_payment_id"),
        sa.UniqueConstraint("invoice_number", name="uq_invoices_invoice_number"),
    )
    op.create_index("ix_invoices_issued_at", "invoices", ["issued_at"])
    op.execute("""
        CREATE FUNCTION reject_invoice_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'issued invoice snapshots are immutable';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER trg_invoices_immutable
        BEFORE UPDATE OR DELETE ON invoices
        FOR EACH ROW EXECUTE FUNCTION reject_invoice_mutation()
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_invoices_immutable ON invoices")
    op.execute("DROP FUNCTION IF EXISTS reject_invoice_mutation()")
    op.drop_index("ix_invoices_issued_at", table_name="invoices")
    op.drop_table("invoices")
