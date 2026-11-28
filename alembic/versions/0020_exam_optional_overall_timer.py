"""Allow question timers without an overall examination duration.

Revision ID: 0020_exam_optional_overall_timer
Revises: 0019_exam_workflow_features
"""
from alembic import op
import sqlalchemy as sa


revision = "0020_exam_optional_overall_timer"
down_revision = "0019_exam_workflow_features"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "exams",
        "duration_minutes",
        existing_type=sa.Integer(),
        nullable=True,
    )


def downgrade():
    op.execute("UPDATE exams SET duration_minutes = 60 WHERE duration_minutes IS NULL")
    op.alter_column(
        "exams",
        "duration_minutes",
        existing_type=sa.Integer(),
        nullable=False,
    )
