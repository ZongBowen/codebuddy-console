from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint("enterprise_id", "normalized_name"),
        CheckConstraint("length(trim(normalized_name)) > 0"),
        CheckConstraint("version >= 1"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    name: Mapped[str]
    normalized_name: Mapped[str]
    version: Mapped[int]
    archived_at: Mapped[str | None]


def _reference(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ("enterprise_id", column), (f"{table}.enterprise_id", f"{table}.id")
    )


class Assignment(Base):
    __tablename__ = "department_assignments"
    __table_args__ = (
        _reference("member_id", "members"),
        _reference("department_id", "departments"),
        _reference("actor_id", "accounts"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from"),
        CheckConstraint("(department_id IS NULL) = (department_name IS NULL)"),
        Index("ix_assignment_history", "enterprise_id", "member_id", "valid_from"),
        Index("ix_assignment_roster", "enterprise_id", "department_id", "valid_to"),
        Index(
            "uq_assignment_open",
            "enterprise_id",
            "member_id",
            unique=True,
            sqlite_where=text("valid_to IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    member_id: Mapped[int]
    department_id: Mapped[int | None]
    department_name: Mapped[str | None]
    actor_id: Mapped[int | None]
    valid_from: Mapped[str]
    valid_to: Mapped[str | None]


class DepartmentEvent(Base):
    __tablename__ = "department_events"
    __table_args__ = (
        _reference("actor_id", "accounts"),
        _reference("member_id", "members"),
        _reference("previous_id", "departments"),
        _reference("department_id", "departments"),
        CheckConstraint("kind IN ('created', 'renamed', 'archived', 'assigned', 'departed')"),
        CheckConstraint("(kind IN ('assigned', 'departed')) = (member_id IS NOT NULL)"),
        CheckConstraint("(kind = 'departed') = (actor_id IS NULL)"),
        Index("ix_department_events", "enterprise_id", "member_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    recorded_at: Mapped[str]
    request_id: Mapped[str]
    actor_id: Mapped[int | None]
    actor_role: Mapped[str | None]
    kind: Mapped[str]
    member_id: Mapped[int | None]
    previous_id: Mapped[int | None]
    previous_name: Mapped[str | None]
    department_id: Mapped[int | None]
    department_name: Mapped[str | None]
    reason: Mapped[str | None]
