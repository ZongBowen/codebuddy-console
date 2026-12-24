"""用量查询的输入。采集结果不参与选人和授权。"""

from sqlalchemy import JSON, Boolean, CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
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
