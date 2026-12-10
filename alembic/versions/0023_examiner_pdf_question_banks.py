"""Store named PDF question-bank uploads owned by examiners."""

from alembic import op
import sqlalchemy as sa


revision = "0023_examiner_pdf_question_banks"
down_revision = "0022_named_question_banks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "examiner_pdf_question_banks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False, server_default="application/pdf"),
        sa.Column("file_data", sa.LargeBinary(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_examiner_pdf_question_banks_id", "examiner_pdf_question_banks", ["id"])
    op.create_index("ix_examiner_pdf_question_banks_created_by", "examiner_pdf_question_banks", ["created_by"])


def downgrade():
    op.drop_index("ix_examiner_pdf_question_banks_created_by", table_name="examiner_pdf_question_banks")
    op.drop_index("ix_examiner_pdf_question_banks_id", table_name="examiner_pdf_question_banks")
    op.drop_table("examiner_pdf_question_banks")
