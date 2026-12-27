"""调额批次、执行代次与复核证据。"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("quota_operations", sa.Column("owner", sa.String()))
    op.add_column("quota_operation_items", sa.Column("note", sa.String()))
    op.add_column("quota_audit_logs", sa.Column("evidence", sa.JSON()))
    op.create_table(
        "quota_batches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enterprise_id", sa.String(), nullable=False),
        sa.Column("operation_id", sa.Integer(), nullable=False),
        sa.Column("intent_at", sa.String(), nullable=False),
        sa.Column("finished_at", sa.String()),
        sa.Column("upstream_id", sa.String()),
        sa.Column("affected_count", sa.Integer()),
        sa.Column("error", sa.String()),
        sa.Column("next_check_at", sa.String()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "operation_id"],
            ["quota_operations.enterprise_id", "quota_operations.id"],
        ),
        sa.UniqueConstraint("enterprise_id", "operation_id", "id"),
        sa.CheckConstraint("affected_count IS NULL OR affected_count >= 0"),
        sa.CheckConstraint("attempts >= 0"),
    )
    op.create_index("ix_quota_check", "quota_batches", ["enterprise_id", "next_check_at"])
    op.create_table(
        "quota_batch_targets",
        sa.Column("enterprise_id", sa.String(), primary_key=True),
        sa.Column("operation_id", sa.Integer(), primary_key=True),
        sa.Column("member_id", sa.Integer(), primary_key=True),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "operation_id", "batch_id"],
            ["quota_batches.enterprise_id", "quota_batches.operation_id", "quota_batches.id"],
        ),
        sa.ForeignKeyConstraint(
            ["enterprise_id", "operation_id", "member_id"],
            [
                "quota_operation_items.enterprise_id",
                "quota_operation_items.operation_id",
                "quota_operation_items.member_id",
            ],
        ),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM quota_operations WHERE started_at IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("已有调额执行记录，不能删除发送意图与复核证据")
    op.drop_table("quota_batch_targets")
    op.drop_table("quota_batches")
    op.drop_column("quota_audit_logs", "evidence")
    op.drop_column("quota_operation_items", "note")
    op.drop_column("quota_operations", "owner")
