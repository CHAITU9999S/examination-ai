"""Record whether completed marks were finalized by AI or an Examiner.

Revision ID: 0043_evaluation_provenance
Revises: 0042_suspicious_activity_controls
"""
from alembic import op
import sqlalchemy as sa

revision = "0043_evaluation_provenance"
down_revision = "0042_suspicious_activity_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("answers", sa.Column("evaluation_source", sa.String(length=20), nullable=True))
    op.add_column("answers", sa.Column("evaluated_by_name", sa.String(length=150), nullable=True))
    op.add_column("answers", sa.Column("evaluated_at", sa.DateTime(), nullable=True))
    op.add_column("results", sa.Column("evaluation_type", sa.String(length=20), nullable=True))
    op.add_column("results", sa.Column("evaluator_name", sa.String(length=300), nullable=True))


def downgrade():
    op.drop_column("results", "evaluator_name")
    op.drop_column("results", "evaluation_type")
    op.drop_column("answers", "evaluated_at")
    op.drop_column("answers", "evaluated_by_name")
    op.drop_column("answers", "evaluation_source")
