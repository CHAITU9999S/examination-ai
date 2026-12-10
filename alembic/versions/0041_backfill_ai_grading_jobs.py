"""Queue eligible legacy subjective answers for AI first-pass evaluation.

Revision ID: 0041_backfill_ai_grading_jobs
Revises: 0040_pdf_source_integrity
"""
from alembic import op
import sqlalchemy as sa


revision = "0041_backfill_ai_grading_jobs"
down_revision = "0040_pdf_source_integrity"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    bind.execute(sa.text("""
        INSERT INTO ai_grading_jobs (
            answer_id,
            status,
            attempts,
            max_attempts,
            next_attempt_at,
            created_at,
            updated_at
        )
        SELECT
            answers.id,
            'pending',
            0,
            5,
            CURRENT_TIMESTAMP,
            CURRENT_TIMESTAMP,
            CURRENT_TIMESTAMP
        FROM answers
        JOIN exam_sessions
            ON exam_sessions.id = answers.session_id
        JOIN question_bank
            ON question_bank.id = answers.question_id
        WHERE exam_sessions.status IN ('submitted', 'auto_submitted')
          AND question_bank.question_type IN ('short_answer', 'long_answer', 'image_upload')
          AND (
              (answers.answer_text IS NOT NULL AND length(trim(answers.answer_text)) > 0)
              OR answers.image_data IS NOT NULL
          )
          AND answers.awarded_marks IS NULL
          AND answers.ai_suggested_marks IS NULL
          AND (
              (question_bank.expected_answer IS NOT NULL AND length(trim(question_bank.expected_answer)) > 0)
              OR (question_bank.model_answer_text IS NOT NULL AND length(trim(question_bank.model_answer_text)) > 0)
              OR question_bank.expected_answer_image_data IS NOT NULL
          )
          AND NOT EXISTS (
              SELECT 1
              FROM ai_grading_jobs
              WHERE ai_grading_jobs.answer_id = answers.id
          )
    """))


def downgrade():
    # Do not delete queued jobs during downgrade: they may already have been
    # processed, retried, or completed after this migration was applied.
    pass
