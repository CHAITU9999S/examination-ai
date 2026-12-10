"""Track mark revisions independently for each student's examination paper.

Revision ID: 0039_exam_paper_result_revisions
Revises: 0038_user_creator_and_email_uniqueness
"""
from alembic import op
import sqlalchemy as sa


revision = "0039_exam_paper_result_revisions"
down_revision = "0038_user_creator_and_email_uniqueness"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "exam_sessions",
        sa.Column("mark_revision_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "exam_paper_mark_revisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("exam_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("revision_type", sa.String(length=30), nullable=False, server_default="examiner_revision"),
        sa.Column("marks_snapshot", sa.JSON(), nullable=False),
        sa.Column("changed_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("session_id", "revision_number", name="uq_exam_paper_mark_revision"),
    )
    op.create_index(
        "ix_exam_paper_mark_revisions_session",
        "exam_paper_mark_revisions",
        ["session_id"],
    )


def downgrade():
    op.drop_index("ix_exam_paper_mark_revisions_session", table_name="exam_paper_mark_revisions")
    op.drop_table("exam_paper_mark_revisions")
    op.drop_column("exam_sessions", "mark_revision_count")
