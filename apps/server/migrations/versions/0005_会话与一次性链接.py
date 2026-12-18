"""会话与一次性链接"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _email_events(*, legacy: bool) -> None:
    # 回退时若已有新事件，旧 CHECK 会阻止复制并回滚，避免丢失操作历史。
    op.rename_table("account_email_events", "previous_email_events")
    kinds = "'bootstrap', 'opened', 'source_changed'"
    actors = "'opened'"
    if not legacy:
        kinds += ", 'rebound', 'recovered'"
        actors += ", 'rebound'"
    op.create_table(
        "account_email_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("recorded_at", sa.String(), nullable=False),
        sa.Column("login_email", sa.String(), nullable=False),
        sa.Column("normalized_email", sa.String(), nullable=False),
        sa.CheckConstraint(f"kind IN ({kinds})"),
        sa.CheckConstraint(f"(kind IN ({actors})) = (actor_id IS NOT NULL)"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "account_id"], ["accounts.enterprise_id", "accounts.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"], ["accounts.enterprise_id", "accounts.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "run_id"],
            ["directory_sync_runs.enterprise_id", "directory_sync_runs.id"],
        ),
    )
    op.execute("INSERT INTO account_email_events SELECT * FROM previous_email_events")
    op.drop_table("previous_email_events")


def upgrade() -> None:
    _email_events(legacy=False)

    op.create_table(
        "account_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("recorded_at", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "account_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "run_id"],
            ["directory_sync_runs.enterprise_id", "directory_sync_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("account_events", schema=None) as batch_op:
        batch_op.create_index(
            "ix_account_events_account", ["enterprise_id", "account_id", "id"], unique=False
        )

    op.create_table(
        "account_tokens",
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("session_version", sa.Integer(), nullable=False),
        sa.Column("normalized_email", sa.String(), nullable=False),
        sa.Column("purpose", sa.String(), nullable=False),
        sa.Column("expires_at", sa.String(), nullable=False),
        sa.Column("consumed_at", sa.String(), nullable=True),
        sa.Column("revoked_at", sa.String(), nullable=True),
        sa.CheckConstraint("purpose IN ('activation', 'reset')"),
        sa.CheckConstraint("consumed_at IS NULL OR revoked_at IS NULL"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "account_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.PrimaryKeyConstraint("digest"),
    )
    with op.batch_alter_table("account_tokens", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_account_tokens_expires_at"), ["expires_at"], unique=False
        )
        batch_op.create_index("ix_tokens_account", ["enterprise_id", "account_id"], unique=False)

    op.create_table(
        "sessions",
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("session_version", sa.Integer(), nullable=True),
        sa.Column("idle_until", sa.String(), nullable=False),
        sa.Column("expires_at", sa.String(), nullable=False),
        sa.Column("revoked_at", sa.String(), nullable=True),
        sa.CheckConstraint("(account_id IS NULL) = (session_version IS NULL)"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "account_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.PrimaryKeyConstraint("digest"),
    )
    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.create_index("ix_sessions_account", ["enterprise_id", "account_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_sessions_expires_at"), ["expires_at"], unique=False)


def downgrade() -> None:
    _email_events(legacy=True)

    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_sessions_expires_at"))
        batch_op.drop_index("ix_sessions_account")

    op.drop_table("sessions")
    with op.batch_alter_table("account_tokens", schema=None) as batch_op:
        batch_op.drop_index("ix_tokens_account")
        batch_op.drop_index(batch_op.f("ix_account_tokens_expires_at"))

    op.drop_table("account_tokens")
    with op.batch_alter_table("account_events", schema=None) as batch_op:
        batch_op.drop_index("ix_account_events_account")

    op.drop_table("account_events")
