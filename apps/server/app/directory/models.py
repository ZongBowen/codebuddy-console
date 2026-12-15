from sqlalchemy import Boolean, CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class DirectorySyncRun(Base):
    __tablename__ = "directory_sync_runs"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        CheckConstraint("status IN ('running', 'failed', 'published')"),
        CheckConstraint("(status = 'published') = (sampled_at IS NOT NULL)"),
        Index("ix_directory_runs_status", "enterprise_id", "status", "id"),
        Index(
            "uq_directory_running",
            "enterprise_id",
            unique=True,
            sqlite_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    status: Mapped[str]
    scan: Mapped[int]
    page_num: Mapped[int]
    total_count: Mapped[int | None]
    request_id: Mapped[str | None]
    error: Mapped[str | None]
    sampled_at: Mapped[str | None]


class SourceFields:
    user_id: Mapped[str]
    user_name: Mapped[str]
    email: Mapped[str | None]
    joined_at: Mapped[str | None]
    enabled: Mapped[bool] = mapped_column(Boolean(create_constraint=True))


class DirectorySyncItem(SourceFields, Base):
    __tablename__ = "directory_sync_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ("enterprise_id", "run_id"),
            ("directory_sync_runs.enterprise_id", "directory_sync_runs.id"),
        ),
        UniqueConstraint("enterprise_id", "run_id", "scan", "user_id"),
        CheckConstraint("scan IN (1, 2) AND page_num >= 1"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    run_id: Mapped[int]
    scan: Mapped[int]
    page_num: Mapped[int]


class Member(SourceFields, Base):
    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint("enterprise_id", "user_id"),
        CheckConstraint("version >= 1"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    present: Mapped[bool] = mapped_column(Boolean(create_constraint=True))
    version: Mapped[int]
