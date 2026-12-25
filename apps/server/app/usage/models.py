"""用量查询的输入。采集结果不参与选人和授权。"""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _reference(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ("enterprise_id", column), (f"{table}.enterprise_id", f"{table}.id")
    )


class QuotaCycle(Base):
    __tablename__ = "quota_cycles"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint(
            "enterprise_id",
            "profile",
            "cycle_type",
            "cycle_mode",
            "cycle_start",
            "cycle_end",
            "next_cycle_start",
        ),
        CheckConstraint("(start_at IS NULL) = (end_exclusive IS NULL)"),
        CheckConstraint("start_at < end_exclusive"),
        Index("ix_quota_cycles_start", "enterprise_id", "start_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    profile: Mapped[str]
    cycle_type: Mapped[str]
    cycle_mode: Mapped[str]
    cycle_start: Mapped[str]
    cycle_end: Mapped[str]
    next_cycle_start: Mapped[str]
    observed_at: Mapped[str]
    start_at: Mapped[str | None]
    end_exclusive: Mapped[str | None]


class UsageQuery(Base):
    __tablename__ = "usage_queries"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        _reference("actor_id", "accounts"),
        _reference("cycle_id", "quota_cycles"),
        _reference("scope_department_id", "departments"),
        _reference("department_id", "departments"),
        CheckConstraint("start_at < actual_end AND actual_end <= end_exclusive"),
        CheckConstraint("actual_end <= created_at"),
        CheckConstraint("NOT unassigned OR department_id IS NULL"),
        Index("ix_usage_query_queue", "enterprise_id", "status", "id"),
        CheckConstraint("status IN ('scope_only', 'queued', 'running', 'complete', 'failed')"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    actor_id: Mapped[int]
    scope_department_id: Mapped[int | None]
    department_id: Mapped[int | None]
    unassigned: Mapped[bool] = mapped_column(Boolean(create_constraint=True))
    requested_member_ids: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True))
    cycle_id: Mapped[int | None]
    start_at: Mapped[str]
    end_exclusive: Mapped[str]
    actual_end: Mapped[str]
    created_at: Mapped[str]
    time_zone: Mapped[str]
    confirmation_time: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="scope_only")
    session_digest: Mapped[str | None]
    failure_reason: Mapped[str | None]
    collected_start: Mapped[str | None]
    collected_end: Mapped[str | None]
    report: Mapped[dict[str, object] | None] = mapped_column(JSON(none_as_null=True))


class UsageQueryTarget(Base):
    __tablename__ = "usage_query_targets"
    __table_args__ = (
        _reference("query_id", "usage_queries"),
        _reference("member_id", "members"),
        _reference("department_id", "departments"),
        UniqueConstraint("enterprise_id", "query_id", "member_id"),
        UniqueConstraint("enterprise_id", "query_id", "user_id"),
        CheckConstraint("(department_id IS NULL) = (department_name IS NULL)"),
        CheckConstraint("(department_id IS NULL) = (department_version IS NULL)"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    query_id: Mapped[int]
    member_id: Mapped[int]
    member_version: Mapped[int]
    user_id: Mapped[str]
    name: Mapped[str]
    unknown_joined_at: Mapped[bool] = mapped_column(Boolean(create_constraint=True))
    present: Mapped[bool] = mapped_column(Boolean(create_constraint=True))
    department_id: Mapped[int | None]
    department_name: Mapped[str | None]
    department_version: Mapped[int | None]


class UsageDayCoverage(Base):
    """已完成提交的企业成员自然日。缺行表示该日尚未核实。"""

    __tablename__ = "usage_day_coverage"
    __table_args__ = (
        ForeignKeyConstraint(
            ("enterprise_id", "member_id"), ("members.enterprise_id", "members.id")
        ),
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint("enterprise_id", "member_id", "usage_date"),
        CheckConstraint("event_count >= 0"),
        Index("ix_usage_day_coverage_member_date", "enterprise_id", "member_id", "usage_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    member_id: Mapped[int]
    usage_date: Mapped[str]
    event_count: Mapped[int]
    total_consumed: Mapped[str]
    collected_at: Mapped[str]
    # 兼容早期只有单点采样时间的记录。新记录保存实际采集区间。
    collected_start: Mapped[str | None]
    collected_end: Mapped[str | None]
    evidence: Mapped[str]


class UsageEvent(Base):
    """上游明细中纳入计费的逐行事件，不按来源标识去重。"""

    __tablename__ = "usage_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ("enterprise_id", "coverage_id"),
            ("usage_day_coverage.enterprise_id", "usage_day_coverage.id"),
        ),
        Index("ix_usage_events_time", "enterprise_id", "coverage_id", "usage_time"),
        CheckConstraint("credit_consumed >= 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    coverage_id: Mapped[int]
    user_id: Mapped[str]
    user_name: Mapped[str | None]
    usage_time_raw: Mapped[str]
    usage_time: Mapped[str]
    credit_consumed: Mapped[str]
    record_id: Mapped[str | None]
    request_id: Mapped[str | None]
    event_id: Mapped[str | None]
    event_type: Mapped[str | None]
    message_id: Mapped[str | None]
    trigger_id: Mapped[str | None]
    principal_type: Mapped[str]
    consumption_type: Mapped[str | None]
    package_id: Mapped[str | None]
    model_name: Mapped[str | None]
    client: Mapped[str | None]
    client_id: Mapped[str | None]
    app_name: Mapped[str | None]
    app_type: Mapped[str | None]
    instance_id: Mapped[str | None]
    oneid_user_id: Mapped[str | None]
    oneid_union_id: Mapped[str | None]
    oneid_alias_id: Mapped[str | None]
    oneid_username: Mapped[str | None]
    department_id: Mapped[str | None]
    department_info: Mapped[str | None] = mapped_column(Text)
    missing_fields: Mapped[list[str]] = mapped_column(JSON)
