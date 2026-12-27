"""记录调额执行声明、分接口限流时限，按预览顺序读取审计。"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 旧客户端和新版在此前提交相同的确认请求，不能反推实际调额意图。
    op.add_column(
        "quota_operations",
        sa.Column("execution_confirmed", sa.Boolean(), nullable=False, server_default="0"),
    )
    op.create_table(
        "quota_throttles",
        sa.Column("enterprise_id", sa.String(), primary_key=True),
        sa.Column("limits_not_before", sa.String()),
        sa.Column("update_not_before", sa.String()),
    )
    op.execute("""
        INSERT INTO quota_throttles (enterprise_id, limits_not_before)
        SELECT enterprise_id, max(retry_not_before)
        FROM quota_batches WHERE retry_not_before IS NOT NULL GROUP BY enterprise_id
    """)
    op.create_index(
        "ix_quota_audit_preview", "quota_audit_logs", ["enterprise_id", "preview_id", "id"]
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM quota_operations WHERE started_at IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("已有调额执行记录，不能删除发送意图对应的执行授权或限流时限")
    op.drop_index("ix_quota_audit_preview", table_name="quota_audit_logs")
    op.drop_table("quota_throttles")
    op.drop_column("quota_operations", "execution_confirmed")
