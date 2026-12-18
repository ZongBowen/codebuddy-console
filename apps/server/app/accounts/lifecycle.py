"""认证状态变更及审计均在调用方的写事务内完成。"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.accounts.models import Account, AccountEvent, AccountToken, LoginSession
from app.accounts.service import AccountError, available_email, record_email
from app.directory.models import Member

type Purpose = Literal["activation", "reset"]
LINK_TTL = timedelta(hours=24)


def timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def record(
    db: Session,
    account: Account,
    kind: str,
    actor_id: int | None,
    run_id: int,
    now: datetime,
    *,
    request_id: str | None = None,
) -> None:
    db.add(
        AccountEvent(
            enterprise_id=account.enterprise_id,
            account_id=account.id,
            kind=kind,
            request_id=request_id,
            actor_id=actor_id,
            run_id=run_id,
            recorded_at=timestamp(now),
        )
    )


def revoke_links(db: Session, account: Account, now: datetime) -> None:
    db.execute(
        update(AccountToken)
        .where(
            AccountToken.enterprise_id == account.enterprise_id,
            AccountToken.account_id == account.id,
            AccountToken.consumed_at.is_(None),
            AccountToken.revoked_at.is_(None),
        )
        .values(revoked_at=timestamp(now))
    )


def revoke(db: Session, account: Account, now: datetime) -> None:
    account.session_version += 1
    revoke_links(db, account, now)
    db.execute(
        update(LoginSession)
        .where(
            LoginSession.enterprise_id == account.enterprise_id,
            LoginSession.account_id == account.id,
            LoginSession.revoked_at.is_(None),
        )
        .values(revoked_at=timestamp(now))
    )


def revoke_admin(
    db: Session, account: Account, actor_id: int | None, run_id: int, now: datetime, request_id: str
) -> None:
    """调离原处使原角色失效，包括待激活和已一般停用的管理员。"""
    account.role = None
    account.status = "disabled"
    account.password_hash = None
    revoke(db, account, now)
    record(db, account, "admin_revoked_transfer", actor_id, run_id, now, request_id=request_id)


def supervisors(db: Session, enterprise: str) -> list[int]:
    return list(
        db.scalars(
            select(Account.id)
            .join(Member)
            .where(
                Account.enterprise_id == enterprise,
                Account.status == "active",
                Account.role == "super_admin",
                Member.enabled,
                Member.present,
            )
        )
    )


def modify(
    db: Session,
    account: Account,
    actor: Account,
    run_id: int,
    now: datetime,
    *,
    action: str,
    value: str = "",
) -> None:
    if action == "grant_admin":
        if account.role is not None or account.status != "disabled":
            raise AccountError("仅调处撤权的账户可重新授权")
        account.role = "admin"
        account.status = "pending_activation"
        account.password_hash = None
        revoke(db, account, now)
        record(db, account, "admin_regranted", actor.id, run_id, now)
        return
    if account.role is None:
        raise AccountError("管理员角色已撤销，请重新授权并激活")
    if (account.status == "disabled") != (action == "restore"):
        raise AccountError("账户状态已变化，请刷新后复核")
    if action == "role" and (value not in ("admin", "super_admin") or value == account.role):
        raise AccountError("请选择不同的管理角色")
    if supervisors(db, account.enterprise_id) == [account.id]:
        raise AccountError("须保留最后一名可用超级管理员")
    match action:
        case "disable":
            account.status = "disabled"
        case "role":
            account.role = value
        case "email" | "restore":
            if action == "email":
                account.normalized_email = available_email(db, account.enterprise_id, value)
                account.login_email = value.strip()
                record_email(db, account, run_id, now, "rebound", actor.id)
            account.status = "pending_activation"
            account.password_hash = None
        case _:
            raise AccountError("无效的账户操作")
    revoke(db, account, now)
    record(db, account, action if action != "role" else f"role_{value}", actor.id, run_id, now)


def issue(
    db: Session,
    account: Account,
    purpose: Purpose,
    actor_id: int | None,
    run_id: int,
    now: datetime,
    origin: str,
) -> str:
    required = "pending_activation" if purpose == "activation" else "active"
    if account.status != required:
        raise AccountError("当前状态不能签发该用途的链接")
    revoke_links(db, account, now)
    token = secrets.token_urlsafe(32)
    db.add(
        AccountToken(
            digest=digest(token),
            enterprise_id=account.enterprise_id,
            account_id=account.id,
            session_version=account.session_version,
            normalized_email=account.normalized_email,
            purpose=purpose,
            expires_at=timestamp(now + LINK_TTL),
        )
    )
    record(db, account, f"issue_{purpose}", actor_id, run_id, now)
    return f"{origin}/login#{purpose}={token}"


def resolve(
    db: Session, enterprise: str, purpose: Purpose, token: str, now: datetime
) -> tuple[AccountToken, Account]:
    row = db.execute(
        select(AccountToken, Account)
        .join(Account)
        .join(Member)
        .where(
            AccountToken.enterprise_id == enterprise,
            AccountToken.digest == digest(token),
            AccountToken.purpose == purpose,
            AccountToken.consumed_at.is_(None),
            AccountToken.revoked_at.is_(None),
            AccountToken.expires_at > timestamp(now),
            AccountToken.normalized_email == Account.normalized_email,
            AccountToken.session_version == Account.session_version,
            Account.status == ("pending_activation" if purpose == "activation" else "active"),
            Member.present,
            Member.enabled,
        )
    ).one_or_none()
    if row is None:
        raise AccountError("链接无效或已过期，请联系超级管理员重新交付")
    return row[0], row[1]
