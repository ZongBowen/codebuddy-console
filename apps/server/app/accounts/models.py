from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EmailFields:
    login_email: Mapped[str]
    normalized_email: Mapped[str]


class Account(EmailFields, Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("enterprise_id", "id"),
        UniqueConstraint("enterprise_id", "member_id"),
        UniqueConstraint("enterprise_id", "normalized_email"),
        ForeignKeyConstraint(
            ("enterprise_id", "member_id"), ("members.enterprise_id", "members.id")
        ),
        CheckConstraint("role IN ('super_admin', 'admin')"),
        CheckConstraint("status IN ('pending_activation', 'active', 'disabled')"),
        CheckConstraint("status != 'active' OR password_hash IS NOT NULL"),
        CheckConstraint("session_version >= 1"),
        CheckConstraint("length(trim(normalized_email)) > 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    member_id: Mapped[int]
    role: Mapped[str]
    status: Mapped[str]
    password_hash: Mapped[str | None]
    session_version: Mapped[int]


class AccountEmailEvent(EmailFields, Base):
    """本地登录邮箱操作记录。source_changed 仅用于兼容 0003 的历史记录。"""

    __tablename__ = "account_email_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ("enterprise_id", "account_id"), ("accounts.enterprise_id", "accounts.id")
        ),
        ForeignKeyConstraint(
            ("enterprise_id", "actor_id"), ("accounts.enterprise_id", "accounts.id")
        ),
        ForeignKeyConstraint(
            ("enterprise_id", "run_id"),
            ("directory_sync_runs.enterprise_id", "directory_sync_runs.id"),
        ),
        CheckConstraint("kind IN ('bootstrap', 'opened', 'source_changed')"),
        CheckConstraint("(kind = 'opened') = (actor_id IS NOT NULL)"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    account_id: Mapped[int]
    actor_id: Mapped[int | None]
    run_id: Mapped[int]
    kind: Mapped[str]
    recorded_at: Mapped[str]
