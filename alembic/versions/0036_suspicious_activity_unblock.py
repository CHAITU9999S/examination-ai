"""Add configurable suspicious-activity limits and unblock workflow."""

from alembic import op
import sqlalchemy as sa


revision = "0036_suspicious_activity_unblock"
down_revision = ("0035_final_exam_face_capture", "0020_durable_ai_grading_jobs")
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "exams",
        sa.Column("suspicious_activity_limits", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    op.create_table(
        "exam_block_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("exam_id", sa.Integer(), sa.ForeignKey("exams.id"), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("exam_sessions.id"), nullable=False),
        sa.Column("triggering_event_id", sa.Integer(), sa.ForeignKey("proctor_events.id"), nullable=True),
        sa.Column("activity_type", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("event_details", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_exam_block_requests_exam_id", "exam_block_requests", ["exam_id"])
    op.create_index("ix_exam_block_requests_student_id", "exam_block_requests", ["student_id"])
    op.create_index("ix_exam_block_requests_session_id", "exam_block_requests", ["session_id"])
    op.create_index("ix_exam_block_requests_status", "exam_block_requests", ["status"])
    op.create_index(
        "ix_exam_block_requests_exam_student_status",
        "exam_block_requests",
        ["exam_id", "student_id", "status"],
    )


def downgrade():
    op.drop_index("ix_exam_block_requests_exam_student_status", table_name="exam_block_requests")
    op.drop_index("ix_exam_block_requests_status", table_name="exam_block_requests")
    op.drop_index("ix_exam_block_requests_session_id", table_name="exam_block_requests")
    op.drop_index("ix_exam_block_requests_student_id", table_name="exam_block_requests")
    op.drop_index("ix_exam_block_requests_exam_id", table_name="exam_block_requests")
    op.drop_table("exam_block_requests")
    op.drop_column("exams", "suspicious_activity_limits")
