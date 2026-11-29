"""Merge the two account refresh-token migration branches."""

revision = "0034_merge_account_refresh_heads"
down_revision = (
    "0033_account_refresh_tokens",
    "0033_account_token_refresh",
)
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
