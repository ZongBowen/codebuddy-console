"""调处撤销管理角色，账户事件按请求关联调处。"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

# 0006 中所有直接引用 accounts 的子表，彼此没有外键。
REFERENCES = (
    "account_email_events",
    "account_events",
    "sessions",
    "account_tokens",
    "department_assignments",
    "department_events",
)


def _accounts(*, nullable: bool) -> None:
    # SQLite 不支持直接去掉 NOT NULL。保持外键开启，在迁移事务中暂存子表数据，
    # 替换父表后原样写回，保留原子表、索引及所有历史 ID。
    op.create_table(
        "new_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(), nullable=nullable),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("session_version", sa.Integer(), nullable=False),
        sa.Column("login_email", sa.String(), nullable=False),
        sa.Column("normalized_email", sa.String(), nullable=False),
        sa.CheckConstraint("role IN ('super_admin', 'admin')"),
        sa.CheckConstraint("status IN ('pending_activation', 'active', 'disabled')"),
        sa.CheckConstraint("status != 'active' OR password_hash IS NOT NULL"),
        sa.CheckConstraint("length(trim(normalized_email)) > 0"),
        sa.CheckConstraint("session_version >= 1"),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "member_id"], ["members.enterprise_id", "members.id"]
        ),
        sa.UniqueConstraint("enterprise_id", "id"),
        sa.UniqueConstraint("enterprise_id", "member_id"),
        sa.UniqueConstraint("enterprise_id", "normalized_email"),
        *(
            [
                sa.CheckConstraint(
                    "role IS NOT NULL OR (status = 'disabled' AND password_hash IS NULL)"
                )
            ]
            if nullable
            else []
        ),
    )
    # 旧结构不能表示无角色账户。降级时由 NOT NULL 拒绝，禁止推断原角色。
    fields = (
        "id, enterprise_id, member_id, role, status, password_hash, session_version, "
        "login_email, normalized_email"
    )
    op.execute(f"INSERT INTO new_accounts ({fields}) SELECT {fields} FROM accounts")
    for table in REFERENCES:
        op.execute(f"CREATE TEMP TABLE saved_{table} AS SELECT * FROM {table}")
        op.execute(f"DELETE FROM {table}")
    op.drop_table("accounts")
    op.rename_table("new_accounts", "accounts")
    for table in REFERENCES:
        op.execute(f"INSERT INTO {table} SELECT * FROM saved_{table}")
        op.execute(f"DROP TABLE temp.saved_{table}")


def upgrade() -> None:
    _accounts(nullable=True)
    op.add_column("account_events", sa.Column("request_id", sa.String(), nullable=True))


def downgrade() -> None:
    _accounts(nullable=False)
    op.drop_column("account_events", "request_id")
