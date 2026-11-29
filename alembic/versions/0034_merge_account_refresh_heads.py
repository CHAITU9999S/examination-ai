"""Merge refresh-token migration branches and preserve existing sessions."""

from alembic import op


revision = "0034_merge_account_refresh_heads"
down_revision = (
    "0033_account_refresh_tokens",
    "0033_account_token_refresh",
)
branch_labels = None
depends_on = None


def upgrade():
    # Keep refresh credentials issued before the column rename. Existing
    # browser sessions can then continue without forcing another login.
    op.execute(
        "UPDATE users "
        "SET account_refresh_token_hash = active_refresh_token_hash "
        "WHERE account_refresh_token_hash IS NULL "
        "AND active_refresh_token_hash IS NOT NULL"
    )


def downgrade():
    pass
