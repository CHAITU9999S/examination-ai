"""Add per-examination suspicious activity enable switches.

Revision ID: 0042_suspicious_activity_controls
Revises: 0041_backfill_ai_grading_jobs
"""
from alembic import op
import sqlalchemy as sa

revision = "0042_suspicious_activity_controls"
down_revision = "0041_backfill_ai_grading_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "exams",
        sa.Column("suspicious_activity_enabled", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )


def downgrade():
    op.drop_column("exams", "suspicious_activity_enabled")
