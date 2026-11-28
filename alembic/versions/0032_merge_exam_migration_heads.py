"""Merge the optional overall timer migration with the main migration history.

Revision ID: 0032_merge_exam_migration_heads
Revises: 0031_exam_total_marks, 0020_exam_optional_overall_timer
"""
revision = "0032_merge_exam_migration_heads"
down_revision = ("0031_exam_total_marks", "0020_exam_optional_overall_timer")
branch_labels = None
depends_on = None


def upgrade():
    # Both parent revisions contain independent schema changes.
    # This revision joins their histories without applying additional DDL.
    pass


def downgrade():
    # Alembic can downgrade to either parent revision.
    pass
