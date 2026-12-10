"""Track account creators and enforce case-insensitive global email uniqueness."""

from alembic import op
import sqlalchemy as sa


revision = "0038_user_creator_and_email_uniqueness"
down_revision = "0037_mandatory_exam_questions"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()

    duplicate = bind.execute(sa.text("""
        SELECT lower(trim(email)) AS normalized_email, count(*) AS account_count
        FROM users
        GROUP BY lower(trim(email))
        HAVING count(*) > 1
        LIMIT 1
    """)).first()
    if duplicate:
        raise RuntimeError(
            "Cannot enforce unique email addresses: existing accounts contain "
            f"a case-insensitive duplicate for {duplicate.normalized_email}. "
            "Resolve the duplicate accounts before rerunning this migration."
        )

    op.add_column(
        "users",
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_users_created_by_user_id_users",
        "users",
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_users_created_by_user_id",
        "users",
        ["created_by_user_id"],
        unique=False,
    )

    # Backfill only where an explicit account-creation audit event exists.
    bind.execute(sa.text("""
        UPDATE users
        SET created_by_user_id = (
            SELECT logs.actor_user_id
            FROM admin_activity_logs AS logs
            WHERE logs.target_user_id = users.id
              AND logs.action IN (
                  'student_created',
                  'examiner_created',
                  'admin_created',
                  'student_created_by_examiner'
              )
            ORDER BY logs.created_at ASC, logs.id ASC
            LIMIT 1
        )
        WHERE created_by_user_id IS NULL
    """))

    # Store normalized email values and enforce uniqueness across every role.
    bind.execute(sa.text("UPDATE users SET email = lower(trim(email))"))
    op.create_index(
        "uq_users_email_lower",
        "users",
        [sa.text("lower(email)")],
        unique=True,
    )


def downgrade():
    op.drop_index("uq_users_email_lower", table_name="users")
    op.drop_index("ix_users_created_by_user_id", table_name="users")
    op.drop_constraint(
        "fk_users_created_by_user_id_users",
        "users",
        type_="foreignkey",
    )
    op.drop_column("users", "created_by_user_id")
