"""Merge the legacy PDF question-bank branch with the current grading branch.

Revision ID: 0042_merge_pdf_ai_heads
Revises: 0023_examiner_pdf_question_banks, 0041_backfill_ai_grading_jobs
"""
revision = "0042_merge_pdf_ai_heads"
down_revision = (
    "0023_examiner_pdf_question_banks",
    "0041_backfill_ai_grading_jobs",
)
branch_labels = None
depends_on = None


def upgrade():
    # Both parent branches are already applied before this merge revision.
    pass


def downgrade():
    # A merge-only revision has no schema operations to reverse.
    pass
