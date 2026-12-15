"""Backfill evaluator attribution for already-finalized examination results.

Revision ID: 0044_backfill_evaluation_provenance
Revises: 0043_evaluation_provenance
"""
from alembic import op

from app.services.evaluation_provenance import backfill_evaluation_provenance

revision = "0044_backfill_evaluation_provenance"
down_revision = "0043_evaluation_provenance"
branch_labels = None
depends_on = None


def upgrade():
    backfill_evaluation_provenance(op.get_bind())


def downgrade():
    # Attribution is audit metadata. Keep it when downgrading application code.
    pass
