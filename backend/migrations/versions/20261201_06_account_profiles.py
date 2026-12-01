"""Add editable account profile and password-reset fields.

Revision ID: 20261201_06
Revises: 20261201_05
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa


revision = "20261201_06"
down_revision = "20261201_05"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("profile_photo_filename", sa.String(length=40), nullable=True))
    op.add_column("users", sa.Column("auth_version", sa.Integer(), server_default="0", nullable=False))
    op.create_table(
        "password_reset_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=True),
        sa.Column("ip_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("token_hash", name="uq_password_reset_attempts_token_hash"),
    )
    op.create_index("ix_password_reset_ip_requested", "password_reset_attempts", ["ip_fingerprint", "requested_at"])
    op.create_index("ix_password_reset_user_requested", "password_reset_attempts", ["user_id", "requested_at"])


def downgrade():
    op.drop_index("ix_password_reset_user_requested", table_name="password_reset_attempts")
    op.drop_index("ix_password_reset_ip_requested", table_name="password_reset_attempts")
    op.drop_table("password_reset_attempts")
    op.drop_column("users", "auth_version")
    op.drop_column("users", "profile_photo_filename")
