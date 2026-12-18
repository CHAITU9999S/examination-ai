"""Store explicit student-paper validation state.

Revision ID: 0046_prevalidate_student_papers
Revises: 0045_retry_legacy_evaluation_provenance_backfill
"""
from alembic import op
import sqlalchemy as sa

revision = "0046_prevalidate_student_papers"
down_revision = "0045_retry_legacy_evaluation_provenance_backfill"
branch_labels = None
depends_on = None


def upgrade():
    # Render and the GitHub migration workflow may start together after a merge.
    # Serialize this additive migration so both runners cannot race on DDL.
    op.execute("SELECT pg_advisory_xact_lock(1936028275, 46)")
    op.add_column("exams", sa.Column("paper_validation_fingerprint", sa.String(length=64), nullable=True))
    op.add_column("exams", sa.Column("paper_validation_at", sa.DateTime(), nullable=True))
    op.add_column("exams", sa.Column("paper_validation_by", sa.Integer(), nullable=True))
    op.add_column("exam_sessions", sa.Column("question_marks_snapshot", sa.JSON(), nullable=True))
    op.create_foreign_key(
        "fk_exams_paper_validation_by_users",
        "exams",
        "users",
        ["paper_validation_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint("fk_exams_paper_validation_by_users", "exams", type_="foreignkey")
    op.drop_column("exam_sessions", "question_marks_snapshot")
    op.drop_column("exams", "paper_validation_by")
    op.drop_column("exams", "paper_validation_at")
    op.drop_column("exams", "paper_validation_fingerprint")
