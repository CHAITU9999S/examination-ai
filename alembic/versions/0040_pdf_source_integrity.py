"""Backfill SHA-256 fingerprints for examiner PDF sources.

Revision ID: 0040_pdf_source_integrity
Revises: 0039_exam_paper_result_revisions, 0023_examiner_pdf_question_banks
"""
import hashlib

from alembic import op
import sqlalchemy as sa


revision = "0040_pdf_source_integrity"
down_revision = (
    "0039_exam_paper_result_revisions",
    "0023_examiner_pdf_question_banks",
)
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "examiner_pdf_question_banks",
        sa.Column("content_sha256", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "examiner_pdf_question_banks",
        sa.Column("extracted_text", sa.Text(), nullable=True),
    )

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, file_data FROM examiner_pdf_question_banks ORDER BY id")
    )
    for row in rows:
        raw_pdf = row.file_data
        if raw_pdf is None:
            continue
        digest = hashlib.sha256(bytes(raw_pdf)).hexdigest()
        bind.execute(
            sa.text(
                "UPDATE examiner_pdf_question_banks "
                "SET content_sha256 = :digest WHERE id = :pdf_id"
            ),
            {"digest": digest, "pdf_id": row.id},
        )

    op.create_index(
        "ix_examiner_pdf_question_banks_content_sha256",
        "examiner_pdf_question_banks",
        ["content_sha256"],
        unique=False,
    )


def downgrade():
    op.drop_index(
        "ix_examiner_pdf_question_banks_content_sha256",
        table_name="examiner_pdf_question_banks",
    )
    op.drop_column("examiner_pdf_question_banks", "extracted_text")
    op.drop_column("examiner_pdf_question_banks", "content_sha256")
