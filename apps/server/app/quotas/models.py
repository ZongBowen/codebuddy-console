"""调额快照、持久化排队、逐人占用与追加审计。"""

from sqlalchemy import JSON, CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _reference(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ("enterprise_id", column), (f"{table}.enterprise_id", f"{table}.id")
    )


def _limit(kind: str, value: str) -> CheckConstraint:
    return CheckConstraint(
        f"({kind} = 'limited' AND typeof({value}) = 'integer' "
        f"AND {value} BETWEEN 1 AND 999999999) OR ({kind} <> 'limited' AND {value} IS NULL)"
    )


class QuotaPreview(Base):
    __tablename__ = "quota_previews"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint("enterprise_id", "id", "actor_id"),
        _reference("actor_id", "accounts"),
        _reference("department_id", "departments"),
        _reference("cycle_id", "quota_cycles"),
        _reference("run_id", "directory_sync_runs"),
        CheckConstraint("created_at < expires_at"),
        CheckConstraint("length(trim(reason)) BETWEEN 1 AND 500"),
        CheckConstraint("limit_type IN ('limited', 'unlimited')"),
        _limit("limit_type", "new_limit"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    actor_id: Mapped[int]
    cycle_id: Mapped[int]
    integration_version: Mapped[str]
    department_id: Mapped[int | None]
    roster_version: Mapped[str]
    run_id: Mapped[int]
    limit_type: Mapped[str]
    new_limit: Mapped[int | None]
    reason: Mapped[str]
    created_at: Mapped[str]
    expires_at: Mapped[str]
    cycle_changed_at: Mapped[str | None]
    upstream_requests: Mapped[dict] = mapped_column(JSON)


class QuotaPreviewItem(Base):
    __tablename__ = "quota_preview_items"
    __table_args__ = (
        _reference("preview_id", "quota_previews"),
        _reference("member_id", "members"),
        UniqueConstraint("enterprise_id", "preview_id", "member_id"),
        UniqueConstraint("enterprise_id", "preview_id", "user_id"),
        CheckConstraint("member_version >= 1"),
        CheckConstraint("old_type IN ('limited', 'unlimited', 'unknown')"),
        _limit("old_type", "old_limit"),
        CheckConstraint("status IN ('ready', 'unchanged', 'unknown', 'invalid')"),
        CheckConstraint("old_type <> 'unknown' OR status IN ('unknown', 'invalid')"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    preview_id: Mapped[int]
    member_id: Mapped[int]
    member_version: Mapped[int]
    user_id: Mapped[str]
    name: Mapped[str]
    old_type: Mapped[str]
    old_limit: Mapped[int | None]
    total_used: Mapped[str | None]
    observed_at: Mapped[str | None]
    status: Mapped[str]


class QuotaOperation(Base):
    __tablename__ = "quota_operations"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint("enterprise_id", "id", "preview_id"),
        UniqueConstraint("enterprise_id", "actor_id", "key_digest"),
        UniqueConstraint("preview_id"),
        ForeignKeyConstraint(
            ("enterprise_id", "preview_id", "actor_id"),
            ("quota_previews.enterprise_id", "quota_previews.id", "quota_previews.actor_id"),
        ),
        CheckConstraint("confirmed_at < queue_deadline"),
        CheckConstraint(
            "status IN ('queued', 'expired', 'running', 'verifying', "
            "'needs_review', 'succeeded', 'partial', 'failed')"
        ),
        CheckConstraint("(status IN ('queued', 'expired')) = (started_at IS NULL)"),
        Index("ix_quota_queue", "enterprise_id", "status", "queue_deadline"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    actor_id: Mapped[int]
    preview_id: Mapped[int]
    key_digest: Mapped[str]
    request_digest: Mapped[str]
    confirmed_at: Mapped[str]
    queue_deadline: Mapped[str]
    started_at: Mapped[str | None]
    status: Mapped[str]


class QuotaOperationItem(Base):
    __tablename__ = "quota_operation_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ("enterprise_id", "operation_id", "preview_id"),
            (
                "quota_operations.enterprise_id",
                "quota_operations.id",
                "quota_operations.preview_id",
            ),
        ),
        ForeignKeyConstraint(
            ("enterprise_id", "preview_id", "member_id"),
            (
                "quota_preview_items.enterprise_id",
                "quota_preview_items.preview_id",
                "quota_preview_items.member_id",
            ),
        ),
        UniqueConstraint("enterprise_id", "operation_id", "member_id"),
        Index(
            "uq_quota_member_active",
            "enterprise_id",
            "member_id",
            unique=True,
            sqlite_where=text("released_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    operation_id: Mapped[int]
    preview_id: Mapped[int]
    member_id: Mapped[int]
    status: Mapped[str]
    released_at: Mapped[str | None]


class QuotaAudit(Base):
    __tablename__ = "quota_audit_logs"
    __table_args__ = (
        _reference("actor_id", "accounts"),
        _reference("preview_id", "quota_previews"),
        ForeignKeyConstraint(
            ("enterprise_id", "operation_id", "preview_id"),
            (
                "quota_operations.enterprise_id",
                "quota_operations.id",
                "quota_operations.preview_id",
            ),
        ),
        CheckConstraint("(action = 'preview') = (operation_id IS NULL)"),
        CheckConstraint("(actor_role = 'system') = (actor_id IS NULL)"),
        Index("ix_quota_audit_time", "enterprise_id", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    actor_id: Mapped[int | None]
    actor_role: Mapped[str]
    action: Mapped[str]
    preview_id: Mapped[int]
    operation_id: Mapped[int | None]
    request_id: Mapped[str]
    recorded_at: Mapped[str]
    cycle_request_id: Mapped[str | None]
    cycle_observed_at: Mapped[str | None]
