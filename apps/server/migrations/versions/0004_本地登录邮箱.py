"""登录邮箱由本地账户独立管理，保留原型的历史操作。"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _rebuild_accounts(*, legacy: bool) -> None:
    # 0003 的匿名 CHECK 引用了来源列。连同引用账户的事件表一起重建，
    # 全程启用外键，先复制父表再复制子表，最后按相反顺序清理旧表。
    op.rename_table("account_email_events", "old_email_events")
    op.rename_table("accounts", "old_accounts")
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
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
                sa.Column(
                    "email_review_required", sa.Boolean(create_constraint=True), nullable=False
                ),
                sa.Column("email_source", sa.String(), nullable=False),
                sa.CheckConstraint("email_source IN ('directory', 'manual')"),
            ]
            if legacy
            else []
        ),
    )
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
        sa.CheckConstraint("(kind = 'opened') = (actor_id IS NOT NULL)"),
        sa.CheckConstraint("kind IN ('bootstrap', 'opened', 'source_changed')"),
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
        *(
            [
                sa.Column("directory_email", sa.String(), nullable=True),
                sa.Column("email_source", sa.String(), nullable=False),
                sa.CheckConstraint("email_source IN ('directory', 'manual')"),
            ]
            if legacy
            else []
        ),
    )
    account_fields = (
        "id, enterprise_id, member_id, role, status, password_hash, session_version, "
        "login_email, normalized_email"
    )
    event_fields = (
        "id, enterprise_id, account_id, actor_id, run_id, kind, recorded_at, "
        "login_email, normalized_email"
    )
    # 降级只恢复结构，目录邮箱无法还原。已有绑定均按本地手工设置处理。
    account_extra = ", email_review_required, email_source" if legacy else ""
    account_values = ", 0, 'manual'" if legacy else ""
    event_extra = ", email_source" if legacy else ""
    event_values = ", 'manual'" if legacy else ""
    op.execute(
        f"INSERT INTO accounts ({account_fields}{account_extra}) "
        f"SELECT {account_fields}{account_values} FROM old_accounts"
    )
    op.execute(
        f"INSERT INTO account_email_events ({event_fields}{event_extra}) "
        f"SELECT {event_fields}{event_values} FROM old_email_events"
    )
    op.drop_table("old_email_events")
    op.drop_table("old_accounts")


def upgrade() -> None:
    _rebuild_accounts(legacy=False)
    op.drop_column("directory_sync_items", "email")
    op.drop_column("members", "email")


def downgrade() -> None:
    op.add_column("members", sa.Column("email", sa.String(), nullable=True))
    op.add_column("directory_sync_items", sa.Column("email", sa.String(), nullable=True))
    _rebuild_accounts(legacy=True)
