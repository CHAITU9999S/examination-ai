"""Store the student's final examination face capture."""

from alembic import op
import sqlalchemy as sa


revision = "0035_final_exam_face_capture"
down_revision = "0034_merge_account_refresh_heads"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("exam_sessions", sa.Column("final_face_capture_data", sa.LargeBinary(), nullable=True))
    op.add_column("exam_sessions", sa.Column("final_face_capture_mime_type", sa.String(length=50), nullable=True))
    op.add_column("exam_sessions", sa.Column("final_face_captured_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("exam_sessions", "final_face_captured_at")
    op.drop_column("exam_sessions", "final_face_capture_mime_type")
    op.drop_column("exam_sessions", "final_face_capture_data")
