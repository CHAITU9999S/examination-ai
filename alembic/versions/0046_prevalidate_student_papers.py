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
    bind = op.get_bind()
    # Render's startup command and the GitHub migration workflow can begin
    # together after a production merge. Serialize DDL and re-check the schema
    # after acquiring the lock so the second runner safely skips applied work.
    if bind.dialect.name == "postgresql":
        op.execute("SELECT pg_advisory_xact_lock(1936028275, 46)")

    inspector = sa.inspect(bind)
    exam_columns = {column["name"] for column in inspector.get_columns("exams")}
    if "paper_validation_fingerprint" not in exam_columns:
        op.add_column("exams", sa.Column("paper_validation_fingerprint", sa.String(length=64), nullable=True))
    if "paper_validation_at" not in exam_columns:
        op.add_column("exams", sa.Column("paper_validation_at", sa.DateTime(), nullable=True))
    if "paper_validation_by" not in exam_columns:
        op.add_column("exams", sa.Column("paper_validation_by", sa.Integer(), nullable=True))

    session_columns = {column["name"] for column in sa.inspect(bind).get_columns("exam_sessions")}
    if "question_marks_snapshot" not in session_columns:
        op.add_column("exam_sessions", sa.Column("question_marks_snapshot", sa.JSON(), nullable=True))

    foreign_keys = sa.inspect(bind).get_foreign_keys("exams")
    if not any(item.get("name") == "fk_exams_paper_validation_by_users" for item in foreign_keys):
        op.create_foreign_key(
            "fk_exams_paper_validation_by_users",
            "exams",
            "users",
            ["paper_validation_by"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade():
    bind = op.get_bind()
    foreign_keys = sa.inspect(bind).get_foreign_keys("exams")
    if any(item.get("name") == "fk_exams_paper_validation_by_users" for item in foreign_keys):
        op.drop_constraint("fk_exams_paper_validation_by_users", "exams", type_="foreignkey")
    session_columns = {column["name"] for column in sa.inspect(bind).get_columns("exam_sessions")}
    if "question_marks_snapshot" in session_columns:
        op.drop_column("exam_sessions", "question_marks_snapshot")
    exam_columns = {column["name"] for column in sa.inspect(bind).get_columns("exams")}
    for column_name in ("paper_validation_by", "paper_validation_at", "paper_validation_fingerprint"):
        if column_name in exam_columns:
            op.drop_column("exams", column_name)
