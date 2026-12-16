"""首位超管仅从部署端初始化。后续开通依赖已认证的服务端身份。"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.emails import normalize_email
from app.accounts.models import Account, AccountEmailEvent
from app.core.transactions import cancellable_write, finish
from app.directory.models import DirectorySyncRun, Member
from app.directory.sync import DirectorySync

QUALIFICATION_TTL = timedelta(minutes=15)


class AccountError(Exception):
    """可对外说明的开通失败原因，不包含成员资料。"""


class DirectoryExpired(AccountError):
    """写入前需要刷新资格。"""


@dataclass(frozen=True)
class Actor:
    account_id: int
    session_version: int


def _require_empty(session: Session, enterprise_id: str) -> None:
    existing = session.scalar(
        select(Account.id).where(Account.enterprise_id == enterprise_id).limit(1)
    )
    if existing is not None:
        raise AccountError("本企业已有账户，不能重复初始化")


def _require_p4(session: Session, enterprise_id: str, actor: Actor) -> None:
    eligible = session.scalar(
        select(Account.id)
        .join(Member)
        .where(
            Account.enterprise_id == enterprise_id,
            Account.id == actor.account_id,
            Account.session_version == actor.session_version,
            Account.role == "super_admin",
            Account.status == "active",
            Member.present,
            Member.enabled,
        )
    )
    if eligible is None:
        raise AccountError("只有本企业有效超级管理员可开通账户")


def _create(
    session: Session,
    directory: DirectorySync,
    user_id: UUID,
    role: str,
    *,
    actor: Actor | None,
    email: str,
    bootstrap_run: int | None = None,
) -> int:
    enterprise_id = directory.enterprise_id
    if bootstrap_run is not None:
        _require_empty(session, enterprise_id)
    elif actor is None:
        raise AccountError("需要已认证的超级管理员")
    else:
        _require_p4(session, enterprise_id, actor)
    if role not in ("admin", "super_admin"):
        raise AccountError("管理角色无效")

    run = session.scalar(
        select(DirectorySyncRun)
        .where(
            DirectorySyncRun.enterprise_id == enterprise_id, DirectorySyncRun.status == "published"
        )
        .order_by(DirectorySyncRun.id.desc())
        .limit(1)
    )
    now = directory.clock()
    if (
        not run
        or not run.sampled_at
        or not (timedelta(0) <= now - datetime.fromisoformat(run.sampled_at) <= QUALIFICATION_TTL)
    ):
        raise DirectoryExpired("需要重新同步成员目录")
    if bootstrap_run is not None and run.id != bootstrap_run:
        raise AccountError("初始化目录已变化，请重新同步")

    member = session.scalar(
        select(Member).where(
            Member.enterprise_id == enterprise_id,
            Member.user_id == str(user_id),
            Member.present,
            Member.enabled,
        )
    )
    if member is None:
        raise AccountError("请选择本企业在册且启用的成员")
    existing = session.scalar(
        select(Account.id).where(
            Account.enterprise_id == enterprise_id, Account.member_id == member.id
        )
    )
    if existing is not None:
        raise AccountError("成员已开通账户")

    normalized = normalize_email(email)
    if normalized is None:
        raise AccountError("登录邮箱缺失或无效")
    occupied = session.scalar(
        select(Account.id).where(
            Account.enterprise_id == enterprise_id, Account.normalized_email == normalized
        )
    )
    if occupied is not None:
        raise AccountError("登录邮箱已被占用")

    account = Account(
        enterprise_id=enterprise_id,
        member_id=member.id,
        role=role,
        status="pending_activation",
        session_version=1,
        login_email=email.strip(),
        normalized_email=normalized,
    )
    session.add(account)
    session.flush()
    session.add(
        AccountEmailEvent(
            enterprise_id=enterprise_id,
            account_id=account.id,
            kind="bootstrap" if bootstrap_run is not None else "opened",
            actor_id=actor.account_id if actor else None,
            login_email=account.login_email,
            normalized_email=account.normalized_email,
            run_id=run.id,
            recorded_at=now.astimezone(UTC).isoformat(timespec="microseconds"),
        )
    )
    return account.id


async def bootstrap(directory: DirectorySync, user_id: UUID, *, email: str) -> int:
    """部署端专用。即使有旧目录也必须成功发布本次完整同步。"""

    def preflight() -> None:
        with Session(directory.engine) as session:
            _require_empty(session, directory.enterprise_id)

    await finish(asyncio.get_running_loop().run_in_executor(None, preflight))
    run_id = await directory.sync()
    return await cancellable_write(
        directory.engine,
        _create,
        directory,
        user_id,
        "super_admin",
        actor=None,
        email=email,
        bootstrap_run=run_id,
    )


async def open_account(
    directory: DirectorySync, *, actor: Actor, user_id: UUID, role: str, email: str
) -> int:
    """从会话取得操作者与版本。企业和当前角色由服务端确定。"""

    async def create() -> int:
        return await cancellable_write(
            directory.engine, _create, directory, user_id, role, actor=actor, email=email
        )

    try:
        return await create()
    except DirectoryExpired:
        # 等待合并同步时已释放写锁，重进事务后重新检查 P4 和成员资格。
        await directory.sync()
        return await create()
