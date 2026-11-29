"""Add hashed refresh token storage for account sessions."""

from alembic import op
import sqlalchemy as sa


revision = "0033_account_refresh_tokens"
down_revision = "0032_merge_exam_migration_heads"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("active_refresh_token_hash", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_users_active_refresh_token_hash",
        "users",
        ["active_refresh_token_hash"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_users_active_refresh_token_hash", table_name="users")
    op.drop_column("users", "active_refresh_token_hash")
