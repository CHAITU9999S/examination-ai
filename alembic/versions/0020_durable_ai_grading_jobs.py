"""Create durable AI grading jobs.

Revision ID: 0020_durable_ai_grading_jobs
Revises: 0035_final_exam_face_capture
"""
from alembic import op
import sqlalchemy as sa


revision = "0020_durable_ai_grading_jobs"
down_revision = "0035_final_exam_face_capture"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ai_grading_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "answer_id",
            sa.Integer(),
            sa.ForeignKey("answers.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_ai_grading_jobs_id", "ai_grading_jobs", ["id"])
    op.create_index("ix_ai_grading_jobs_answer_id", "ai_grading_jobs", ["answer_id"])
    op.create_index(
        "ix_ai_grading_jobs_due",
        "ai_grading_jobs",
        ["status", "next_attempt_at"],
    )


def downgrade():
    op.drop_index("ix_ai_grading_jobs_due", table_name="ai_grading_jobs")
    op.drop_index("ix_ai_grading_jobs_answer_id", table_name="ai_grading_jobs")
    op.drop_index("ix_ai_grading_jobs_id", table_name="ai_grading_jobs")
    op.drop_table("ai_grading_jobs")
