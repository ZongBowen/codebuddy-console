"""只读预览不能转成写授权，保存人工处置检查点与上游回查时限。"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 旧版只承诺本地入队，不能推断用户曾同意发送。
    op.add_column(
        "quota_previews",
        sa.Column("write_enabled", sa.Boolean(), nullable=False, server_default="0"),
    )
    op.add_column(
        "quota_previews",
        sa.Column("audit_cursor", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("quota_batches", sa.Column("retry_not_before", sa.String()))
    op.create_index(
        "ix_quota_retry",
        "quota_batches",
        ["enterprise_id", "retry_not_before"],
        sqlite_where=sa.text("retry_not_before IS NOT NULL"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM quota_operations WHERE started_at IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("已有调额执行记录，不能删除发送意图或回查时限")
    op.drop_index("ix_quota_retry", table_name="quota_batches")
    op.drop_column("quota_batches", "retry_not_before")
    op.drop_column("quota_previews", "audit_cursor")
    op.drop_column("quota_previews", "write_enabled")
