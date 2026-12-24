"""周期与用量查询范围"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quota_cycles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("profile", sa.String(), nullable=False),
        sa.Column("cycle_type", sa.String(), nullable=False),
        sa.Column("cycle_mode", sa.String(), nullable=False),
        sa.Column("cycle_start", sa.String(), nullable=False),
        sa.Column("cycle_end", sa.String(), nullable=False),
        sa.Column("next_cycle_start", sa.String(), nullable=False),
        sa.Column("observed_at", sa.String(), nullable=False),
        sa.Column("start_at", sa.String(), nullable=True),
        sa.Column("end_exclusive", sa.String(), nullable=True),
        sa.CheckConstraint("(start_at IS NULL) = (end_exclusive IS NULL)"),
        sa.CheckConstraint("start_at < end_exclusive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "id"),
        sa.UniqueConstraint(
            "enterprise_id",
            "profile",
            "cycle_type",
            "cycle_mode",
            "cycle_start",
            "cycle_end",
            "next_cycle_start",
        ),
    )
    with op.batch_alter_table("quota_cycles", schema=None) as batch_op:
        batch_op.create_index("ix_quota_cycles_start", ["enterprise_id", "start_at"], unique=False)

    op.create_table(
        "member_departures",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("joined_at", sa.String(), nullable=True),
        sa.Column("departed_at", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"],
            ["members.enterprise_id", "members.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("member_departures", schema=None) as batch_op:
        batch_op.create_index(
            "ix_member_departures", ["enterprise_id", "member_id", "departed_at"], unique=False
        )

    # 每次离开都能证明一段在册经历。仅当成员仍离开时，现存加入时间
    # 才可能属于最近的离开记录。此前的加入时间已经被覆盖。
    op.execute("""
        WITH departures AS (
            SELECT enterprise_id, member_id, recorded_at,
                   row_number() OVER (
                       PARTITION BY enterprise_id, member_id ORDER BY recorded_at DESC, id DESC
                   ) AS position
            FROM department_events WHERE kind='departed'
        )
        INSERT INTO member_departures (enterprise_id, member_id, joined_at, departed_at)
        SELECT m.enterprise_id, m.id,
               CASE WHEN m.present=0 AND d.position=1 AND m.joined_at < d.recorded_at
                    THEN m.joined_at END,
               d.recorded_at
        FROM departures d JOIN members m ON m.enterprise_id=d.enterprise_id AND m.id=d.member_id
    """)
    # 从待分配离开时没有事件。若本次经历缺少上界，保守取本企业最近
    # 完整目录的采样时刻。没有可用采样时保持未知。
    op.execute("""
        INSERT INTO member_departures (enterprise_id, member_id, joined_at, departed_at)
        SELECT m.enterprise_id, m.id, m.joined_at,
               (SELECT max(r.sampled_at) FROM directory_sync_runs r
                WHERE r.enterprise_id=m.enterprise_id AND r.status='published')
        FROM members m WHERE m.present=0 AND NOT EXISTS (
            SELECT 1 FROM member_departures d
            WHERE d.enterprise_id=m.enterprise_id AND d.member_id=m.id
              AND (m.joined_at IS NULL OR d.departed_at > m.joined_at)
        )
    """)

    op.create_table(
        "usage_queries",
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
        sa.CheckConstraint("NOT unassigned OR department_id IS NULL"),
        sa.CheckConstraint("actual_end <= created_at"),
        sa.CheckConstraint("start_at < actual_end AND actual_end <= end_exclusive"),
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
            ["enterprise_id", "scope_department_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "id"),
    )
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
            ["enterprise_id", "department_id"],
            ["departments.enterprise_id", "departments.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"],
            ["members.enterprise_id", "members.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "query_id"],
            ["usage_queries.enterprise_id", "usage_queries.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enterprise_id", "query_id", "member_id"),
        sa.UniqueConstraint("enterprise_id", "query_id", "user_id"),
    )


def downgrade() -> None:
    op.drop_table("usage_query_targets")
    op.drop_table("usage_queries")
    with op.batch_alter_table("member_departures", schema=None) as batch_op:
        batch_op.drop_index("ix_member_departures")

    op.drop_table("member_departures")
    with op.batch_alter_table("quota_cycles", schema=None) as batch_op:
        batch_op.drop_index("ix_quota_cycles_start")

    op.drop_table("quota_cycles")
