from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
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
        CheckConstraint("role IS NOT NULL OR (status = 'disabled' AND password_hash IS NULL)"),
        CheckConstraint("length(trim(normalized_email)) > 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    member_id: Mapped[int]
    role: Mapped[str | None]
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
        CheckConstraint(
            "kind IN ('bootstrap', 'opened', 'source_changed', 'rebound', 'recovered')"
        ),
        CheckConstraint("(kind IN ('opened','rebound')) = (actor_id IS NOT NULL)"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    account_id: Mapped[int]
    actor_id: Mapped[int | None]
    run_id: Mapped[int]
    kind: Mapped[str]
    recorded_at: Mapped[str]


def account_reference(column: str = "account_id") -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ("enterprise_id", column), ("accounts.enterprise_id", "accounts.id")
    )


class LoginSession(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        account_reference(),
        CheckConstraint("(account_id IS NULL) = (session_version IS NULL)"),
        Index("ix_sessions_account", "enterprise_id", "account_id"),
    )

    digest: Mapped[str] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    account_id: Mapped[int | None]
    session_version: Mapped[int | None]
    idle_until: Mapped[str]
    expires_at: Mapped[str] = mapped_column(index=True)
    revoked_at: Mapped[str | None]


class AccountToken(Base):
    __tablename__ = "account_tokens"
    __table_args__ = (
        account_reference(),
        CheckConstraint("purpose IN ('activation', 'reset')"),
        CheckConstraint("consumed_at IS NULL OR revoked_at IS NULL"),
        Index("ix_tokens_account", "enterprise_id", "account_id"),
    )

    digest: Mapped[str] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    account_id: Mapped[int]
    session_version: Mapped[int]
    normalized_email: Mapped[str]
    purpose: Mapped[str]
    expires_at: Mapped[str] = mapped_column(index=True)
    consumed_at: Mapped[str | None]
    revoked_at: Mapped[str | None]


class AccountEvent(Base):
    __tablename__ = "account_events"
    __table_args__ = (
        account_reference(),
        account_reference("actor_id"),
        ForeignKeyConstraint(
            ("enterprise_id", "run_id"),
            ("directory_sync_runs.enterprise_id", "directory_sync_runs.id"),
        ),
        Index("ix_account_events_account", "enterprise_id", "account_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    enterprise_id: Mapped[str]
    account_id: Mapped[int]
    actor_id: Mapped[int | None]
    run_id: Mapped[int]
    kind: Mapped[str]
    recorded_at: Mapped[str]
    request_id: Mapped[str | None]
