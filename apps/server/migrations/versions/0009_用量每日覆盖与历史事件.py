"""用量每日覆盖与历史事件"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _create_usage_query_targets() -> None:
    op.create_table(
        "usage_query_targets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("query_id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("member_version", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("unknown_joined_at", sa.Boolean(create_constraint=True), nullable=False),
        sa.Column("present", sa.Boolean(create_constraint=True), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("department_name", sa.String(), nullable=True),
        sa.Column("department_version", sa.Integer(), nullable=True),
        sa.CheckConstraint("(department_id IS NULL) = (department_name IS NULL)"),
        sa.CheckConstraint("(department_id IS NULL) = (department_version IS NULL)"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "department_id"], ["departments.enterprise_id", "departments.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"], ["members.enterprise_id", "members.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "query_id"], ["usage_queries.enterprise_id", "usage_queries.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "query_id", "member_id"),
        sa.UniqueConstraint("enterprise_id", "query_id", "user_id"),
    )


def _backup_usage_query_targets() -> None:
    # SQLite 重建 usage_queries 时不能保留指向父表的外键子表。
    # 先复制并移除子表，父表完成重建后再按原 ID 恢复。
    op.execute(
        """
        CREATE TABLE _usage_query_targets_backup AS
        SELECT id, enterprise_id, query_id, member_id, member_version, user_id, name,
               unknown_joined_at, present, department_id, department_name, department_version
        FROM usage_query_targets
        """
    )
    op.drop_table("usage_query_targets")


def _restore_usage_query_targets() -> None:
    _create_usage_query_targets()
    op.execute(
        """
        INSERT INTO usage_query_targets
            (id, enterprise_id, query_id, member_id, member_version, user_id, name,
             unknown_joined_at, present, department_id, department_name, department_version)
        SELECT id, enterprise_id, query_id, member_id, member_version, user_id, name,
               unknown_joined_at, present, department_id, department_name, department_version
        FROM _usage_query_targets_backup
        """
    )
    op.drop_table("_usage_query_targets_backup")


def _usage_queries_copy() -> sa.Table:
    metadata = sa.MetaData()
    return sa.Table(
        "usage_queries",
        metadata,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("scope_department_id", sa.Integer(), nullable=True),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("unassigned", sa.Boolean(create_constraint=True), nullable=False),
        sa.Column("requested_member_ids", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("cycle_id", sa.Integer(), nullable=True),
        sa.Column("start_at", sa.String(), nullable=False),
        sa.Column("end_exclusive", sa.String(), nullable=False),
        sa.Column("actual_end", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("time_zone", sa.String(), nullable=False),
        sa.Column("confirmation_time", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="scope_only"),
        sa.Column("session_digest", sa.String(), nullable=True),
        sa.Column("failure_reason", sa.String(), nullable=True),
        sa.Column("collected_start", sa.String(), nullable=True),
        sa.Column("collected_end", sa.String(), nullable=True),
        sa.Column("report", sa.JSON(), nullable=True),
        sa.CheckConstraint("actual_end <= created_at"),
        sa.CheckConstraint("start_at < actual_end AND actual_end <= end_exclusive"),
        sa.CheckConstraint("NOT unassigned OR department_id IS NULL"),
        sa.CheckConstraint(
            "status IN ('scope_only', 'queued', 'running', 'complete', 'failed')",
            name="ck_usage_queries_status",
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "actor_id"], ["accounts.enterprise_id", "accounts.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "cycle_id"], ["quota_cycles.enterprise_id", "quota_cycles.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "department_id"], ["departments.enterprise_id", "departments.id"]
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "scope_department_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "id"),
    )


def upgrade() -> None:
    op.add_column(
        "usage_queries",
        sa.Column("status", sa.String(), nullable=False, server_default="scope_only"),
    )
    op.add_column("usage_queries", sa.Column("session_digest", sa.String(), nullable=True))
    op.add_column("usage_queries", sa.Column("failure_reason", sa.String(), nullable=True))
    op.add_column("usage_queries", sa.Column("collected_start", sa.String(), nullable=True))
    op.add_column("usage_queries", sa.Column("collected_end", sa.String(), nullable=True))
    op.add_column("usage_queries", sa.Column("report", sa.JSON(), nullable=True))
    _backup_usage_query_targets()
    # SQLite 重建表时不会自动带回 0008 中的匿名 CHECK，copy_from 显式列出
    # actual_end、待分配和状态约束。alter_column 触发表重建，使状态约束真正写入。
    with op.batch_alter_table(
        "usage_queries",
        copy_from=_usage_queries_copy(),
    ) as batch_op:
        batch_op.alter_column("status", existing_type=sa.String(), nullable=False)
    _restore_usage_query_targets()
    op.create_index("ix_usage_query_queue", "usage_queries", ["enterprise_id", "status", "id"])

    op.create_table(
        "usage_day_coverage",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("usage_date", sa.String(), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.Column("total_consumed", sa.String(), nullable=False),
        sa.Column("collected_at", sa.String(), nullable=False),
        sa.Column("collected_start", sa.String(), nullable=True),
        sa.Column("collected_end", sa.String(), nullable=True),
        sa.Column("evidence", sa.String(), nullable=False),
        sa.CheckConstraint("event_count >= 0"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"], ["members.enterprise_id", "members.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "id"),
        sa.UniqueConstraint("enterprise_id", "member_id", "usage_date"),
    )
    with op.batch_alter_table("usage_day_coverage") as batch_op:
        batch_op.create_index(
            "ix_usage_day_coverage_member_date",
            ["enterprise_id", "member_id", "usage_date"],
            unique=False,
        )

    op.create_table(
        "usage_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("coverage_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("user_name", sa.String(), nullable=True),
        sa.Column("usage_time_raw", sa.String(), nullable=False),
        sa.Column("usage_time", sa.String(), nullable=False),
        sa.Column("credit_consumed", sa.String(), nullable=False),
        sa.Column("record_id", sa.String(), nullable=True),
        sa.Column("request_id", sa.String(), nullable=True),
        sa.Column("event_id", sa.String(), nullable=True),
        sa.Column("event_type", sa.String(), nullable=True),
        sa.Column("message_id", sa.String(), nullable=True),
        sa.Column("trigger_id", sa.String(), nullable=True),
        sa.Column("principal_type", sa.String(), nullable=False),
        sa.Column("consumption_type", sa.String(), nullable=True),
        sa.Column("package_id", sa.String(), nullable=True),
        sa.Column("model_name", sa.String(), nullable=True),
        sa.Column("client", sa.String(), nullable=True),
        sa.Column("client_id", sa.String(), nullable=True),
        sa.Column("app_name", sa.String(), nullable=True),
        sa.Column("app_type", sa.String(), nullable=True),
        sa.Column("instance_id", sa.String(), nullable=True),
        sa.Column("oneid_user_id", sa.String(), nullable=True),
        sa.Column("oneid_union_id", sa.String(), nullable=True),
        sa.Column("oneid_alias_id", sa.String(), nullable=True),
        sa.Column("oneid_username", sa.String(), nullable=True),
        sa.Column("department_id", sa.String(), nullable=True),
        sa.Column("department_info", sa.Text(), nullable=True),
        sa.Column("missing_fields", sa.JSON(), nullable=False),
        sa.CheckConstraint("credit_consumed >= 0"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "coverage_id"],
            ["usage_day_coverage.enterprise_id", "usage_day_coverage.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("usage_events") as batch_op:
        batch_op.create_index(
            "ix_usage_events_time", ["enterprise_id", "coverage_id", "usage_time"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("usage_events") as batch_op:
        batch_op.drop_index("ix_usage_events_time")
    op.drop_table("usage_events")
    with op.batch_alter_table("usage_day_coverage") as batch_op:
        batch_op.drop_index("ix_usage_day_coverage_member_date")
    op.drop_table("usage_day_coverage")
    op.drop_index("ix_usage_query_queue", table_name="usage_queries")
    _backup_usage_query_targets()
    with op.batch_alter_table(
        "usage_queries",
        copy_from=_usage_queries_copy(),
    ) as batch_op:
        batch_op.drop_constraint("ck_usage_queries_status", type_="check")
        for column in (
            "report",
            "collected_end",
            "collected_start",
            "failure_reason",
            "session_digest",
            "status",
        ):
            batch_op.drop_column(column)
    _restore_usage_query_targets()
