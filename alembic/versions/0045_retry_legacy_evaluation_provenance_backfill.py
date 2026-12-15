"""Re-run evaluator attribution backfill for all published or fully scored legacy results.

Revision ID: 0045_retry_legacy_evaluation_provenance_backfill
Revises: 0044_backfill_evaluation_provenance
"""
from alembic import op

from app.services.evaluation_provenance import backfill_evaluation_provenance

revision = "0045_retry_legacy_evaluation_provenance_backfill"
down_revision = "0044_backfill_evaluation_provenance"
branch_labels = None
depends_on = None


def upgrade():
    counts = backfill_evaluation_provenance(op.get_bind())
    print(
        "Legacy evaluator attribution scan: "
        f"{counts['results_updated']} updated; "
        f"{counts['answers_updated']} answers updated; "
        f"{counts['eligible_results']} eligible of "
        f"{counts['results_total']} total result records."
    )


def downgrade():
    # Attribution is audit metadata. Keep it when downgrading application code.
    pass
