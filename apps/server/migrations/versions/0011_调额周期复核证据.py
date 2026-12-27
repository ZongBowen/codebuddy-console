"""调额预览周期失效标记及首次确认的上游观测。"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 旧记录没有保存确认时的独立观测，不能用预览取数或入队时间补写。
    op.add_column("quota_previews", sa.Column("cycle_changed_at", sa.String(), nullable=True))
    op.add_column("quota_audit_logs", sa.Column("cycle_request_id", sa.String(), nullable=True))
    op.add_column("quota_audit_logs", sa.Column("cycle_observed_at", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("quota_audit_logs", "cycle_observed_at")
    op.drop_column("quota_audit_logs", "cycle_request_id")
    op.drop_column("quota_previews", "cycle_changed_at")
