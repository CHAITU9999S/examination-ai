"""Add mandatory flag to examination question assignments."""

from alembic import op
import sqlalchemy as sa


revision = "0037_mandatory_exam_questions"
down_revision = "0036_suspicious_activity_unblock"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "exam_questions",
        sa.Column("is_mandatory", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column("exam_questions", "is_mandatory")
