"""Add persistent randomized examination paper pool.

Revision ID: 0047_exam_paper_pool
Revises: 0046_prevalidate_student_papers
"""
from alembic import op
import sqlalchemy as sa

revision = "0047_exam_paper_pool"
down_revision = "0046_prevalidate_student_papers"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("SELECT pg_advisory_xact_lock(1936028275, 47)")
    inspector = sa.inspect(bind)
    exam_columns = {column["name"] for column in inspector.get_columns("exams")}
    if "paper_pool_fingerprint" not in exam_columns:
        op.add_column("exams", sa.Column("paper_pool_fingerprint", sa.String(length=64), nullable=True))
    if not sa.inspect(bind).has_table("exam_paper_pool"):
        op.create_table(
            "exam_paper_pool",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("exam_id", sa.Integer(), nullable=False),
            sa.Column("signature", sa.String(length=64), nullable=False),
            sa.Column("question_ids", sa.JSON(), nullable=False),
            sa.Column("marks_snapshot", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(length=20), server_default="available", nullable=False),
            sa.Column("allocated_student_id", sa.Integer(), nullable=True),
            sa.Column("allocated_session_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("allocated_at", sa.DateTime(), nullable=True),
            sa.Column("locked_at", sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(["exam_id"], ["exams.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["allocated_student_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["allocated_session_id"], ["exam_sessions.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("exam_id", "signature", name="uq_exam_paper_pool_exam_signature"),
        )
        op.create_index("ix_exam_paper_pool_exam_id", "exam_paper_pool", ["exam_id"])
        op.create_index("ix_exam_paper_pool_status", "exam_paper_pool", ["status"])
        op.create_index("ix_exam_paper_pool_allocated_student_id", "exam_paper_pool", ["allocated_student_id"])
        op.create_index("ix_exam_paper_pool_allocated_session_id", "exam_paper_pool", ["allocated_session_id"])
        op.create_index("ix_exam_paper_pool_exam_status", "exam_paper_pool", ["exam_id", "status"])


def downgrade():
    bind = op.get_bind()
    if sa.inspect(bind).has_table("exam_paper_pool"):
        op.drop_table("exam_paper_pool")
    columns = {column["name"] for column in sa.inspect(bind).get_columns("exams")}
    if "paper_pool_fingerprint" in columns:
        op.drop_column("exams", "paper_pool_fingerprint")
