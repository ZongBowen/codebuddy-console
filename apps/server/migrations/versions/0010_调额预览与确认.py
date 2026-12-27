"""调额预览与确认"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quota_previews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("cycle_id", sa.Integer(), nullable=False),
        sa.Column("integration_version", sa.String(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("roster_version", sa.String(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("limit_type", sa.String(), nullable=False),
        sa.Column("new_limit", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("expires_at", sa.String(), nullable=False),
        sa.Column("upstream_requests", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "(limit_type = 'limited' AND typeof(new_limit) = 'integer' "
            "AND new_limit BETWEEN 1 AND 999999999) OR "
            "(limit_type <> 'limited' AND new_limit IS NULL)"
        ),
        sa.CheckConstraint("limit_type IN ('limited', 'unlimited')"),
        sa.CheckConstraint("created_at < expires_at"),
        sa.CheckConstraint("length(trim(reason)) BETWEEN 1 AND 500"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "cycle_id"],
            ["quota_cycles.enterprise_id", "quota_cycles.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "department_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "run_id"],
            ["directory_sync_runs.enterprise_id", "directory_sync_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "id"),
        sa.UniqueConstraint("enterprise_id", "id", "actor_id"),
    )
    op.create_table(
        "quota_operations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("preview_id", sa.Integer(), nullable=False),
        sa.Column("key_digest", sa.String(), nullable=False),
        sa.Column("request_digest", sa.String(), nullable=False),
        sa.Column("confirmed_at", sa.String(), nullable=False),
        sa.Column("queue_deadline", sa.String(), nullable=False),
        sa.Column("started_at", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.CheckConstraint("(status IN ('queued', 'expired')) = (started_at IS NULL)"),
        sa.CheckConstraint(
            "status IN ('queued', 'expired', 'running', 'verifying', 'needs_review', "
            "'succeeded', 'partial', 'failed')"
        ),
        sa.CheckConstraint("confirmed_at < queue_deadline"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "preview_id", "actor_id"],
            ["quota_previews.enterprise_id", "quota_previews.id", "quota_previews.actor_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "actor_id", "key_digest"),
        sa.UniqueConstraint("enterprise_id", "id"),
        sa.UniqueConstraint("enterprise_id", "id", "preview_id"),
        sa.UniqueConstraint("preview_id"),
    )
    with op.batch_alter_table("quota_operations", schema=None) as batch_op:
        batch_op.create_index(
            "ix_quota_queue", ["enterprise_id", "status", "queue_deadline"], unique=False
        )

    op.create_table(
        "quota_preview_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("preview_id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("member_version", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("old_type", sa.String(), nullable=False),
        sa.Column("old_limit", sa.Integer(), nullable=True),
        sa.Column("total_used", sa.String(), nullable=True),
        sa.Column("observed_at", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.CheckConstraint(
            "(old_type = 'limited' AND typeof(old_limit) = 'integer' "
            "AND old_limit BETWEEN 1 AND 999999999) OR "
            "(old_type <> 'limited' AND old_limit IS NULL)"
        ),
        sa.CheckConstraint("old_type <> 'unknown' OR status IN ('unknown', 'invalid')"),
        sa.CheckConstraint("old_type IN ('limited', 'unlimited', 'unknown')"),
        sa.CheckConstraint("status IN ('ready', 'unchanged', 'unknown', 'invalid')"),
        sa.CheckConstraint("member_version >= 1"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"],
            ["members.enterprise_id", "members.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "preview_id"],
            ["quota_previews.enterprise_id", "quota_previews.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "preview_id", "member_id"),
        sa.UniqueConstraint("enterprise_id", "preview_id", "user_id"),
    )
    op.create_table(
        "quota_audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_role", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("preview_id", sa.Integer(), nullable=False),
        sa.Column("operation_id", sa.Integer(), nullable=True),
        sa.Column("request_id", sa.String(), nullable=False),
        sa.Column("recorded_at", sa.String(), nullable=False),
        sa.CheckConstraint("(action = 'preview') = (operation_id IS NULL)"),
        sa.CheckConstraint("(actor_role = 'system') = (actor_id IS NULL)"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"],
            ["accounts.enterprise_id", "accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "operation_id", "preview_id"],
            [
                "quota_operations.enterprise_id",
                "quota_operations.id",
                "quota_operations.preview_id",
            ],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "preview_id"],
            ["quota_previews.enterprise_id", "quota_previews.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("quota_audit_logs", schema=None) as batch_op:
        batch_op.create_index("ix_quota_audit_time", ["enterprise_id", "recorded_at"], unique=False)

    op.create_table(
        "quota_operation_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("operation_id", sa.Integer(), nullable=False),
        sa.Column("preview_id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("released_at", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "operation_id", "preview_id"],
            [
                "quota_operations.enterprise_id",
                "quota_operations.id",
                "quota_operations.preview_id",
            ],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "preview_id", "member_id"],
            [
                "quota_preview_items.enterprise_id",
                "quota_preview_items.preview_id",
                "quota_preview_items.member_id",
            ],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "operation_id", "member_id"),
    )
    with op.batch_alter_table("quota_operation_items", schema=None) as batch_op:
        batch_op.create_index(
            "uq_quota_member_active",
            ["enterprise_id", "member_id"],
            unique=True,
            sqlite_where=sa.text("released_at IS NULL"),
        )


def downgrade() -> None:
    with op.batch_alter_table("quota_operation_items", schema=None) as batch_op:
        batch_op.drop_index("uq_quota_member_active", sqlite_where=sa.text("released_at IS NULL"))

    op.drop_table("quota_operation_items")
    with op.batch_alter_table("quota_audit_logs", schema=None) as batch_op:
        batch_op.drop_index("ix_quota_audit_time")

    op.drop_table("quota_audit_logs")
    op.drop_table("quota_preview_items")
    with op.batch_alter_table("quota_operations", schema=None) as batch_op:
        batch_op.drop_index("ix_quota_queue")

    op.drop_table("quota_operations")
    op.drop_table("quota_previews")
