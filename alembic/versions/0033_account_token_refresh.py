"""Add rotating refresh credentials for normal account sessions.

Revision ID: 0033_account_token_refresh
Revises: 0032_merge_exam_migration_heads
"""
from alembic import op
import sqlalchemy as sa


revision = "0033_account_token_refresh"
down_revision = "0032_merge_exam_migration_heads"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("account_refresh_token_hash", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_users_account_refresh_token_hash",
        "users",
        ["account_refresh_token_hash"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_users_account_refresh_token_hash", table_name="users")
    op.drop_column("users", "account_refresh_token_hash")
