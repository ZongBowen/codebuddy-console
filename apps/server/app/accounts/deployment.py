"""部署端专用。首次激活交付链接，重新设置直接写入凭据。"""

import asyncio
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.accounts.auth import hasher
from app.accounts.emails import normalize_email
from app.accounts.lifecycle import issue, record, revoke, supervisors
from app.accounts.models import Account, AccountEmailEvent, AccountEvent
from app.accounts.schemas import Password
from app.accounts.service import AccountError, available_email, record_email, require_directory
from app.core.config import public_origin
from app.core.transactions import cancellable_write, finish
from app.directory.models import Member
from app.directory.sync import DirectorySync


def _target(
    db: Session, directory: DirectorySync, run_id: int, uid: UUID
) -> tuple[Member, Account | None]:
    enterprise = directory.enterprise_id
    if require_directory(db, directory).id != run_id:
        raise AccountError("本轮目录已变化，请重新核验")
    if db.scalar(select(Account.id).where(Account.enterprise_id == enterprise).limit(1)) is None:
        raise AccountError("企业尚未初始化")
    row = db.execute(
        select(Member, Account)
        .outerjoin(Account)
        .where(
            Member.enterprise_id == enterprise,
            Member.user_id == str(uid),
            Member.present,
            Member.enabled,
        )
    ).one_or_none()
    if row is None:
        raise AccountError("成员不在册或已禁用")
    return row[0], row[1]


def _initial_accounts(enterprise: str) -> Select[int]:
    # 重发激活链接不改变版本。首次激活、恢复或换绑都会递增版本。
    return (
        select(Account.id)
        .join(AccountEmailEvent, AccountEmailEvent.account_id == Account.id)
        .where(
            Account.enterprise_id == enterprise,
            AccountEmailEvent.kind == "bootstrap",
            Account.session_version == 1,
            Account.role == "super_admin",
            Account.status == "pending_activation",
        )
    )


async def deliver(directory: DirectorySync, uid: UUID, email: str, origin: str) -> str:
    origin = public_origin(origin)
    enterprise = directory.enterprise_id
    normalized = normalize_email(email)
    if not normalized:
        raise AccountError("请核对登录邮箱")
    run_id = await directory.sync()

    def prepare(db: Session) -> str:
        _, account = _target(db, directory, run_id, uid)
        if supervisors(db, enterprise):
            raise AccountError("已有可用超级管理员，请通过账户管理交付")
        if not account or db.scalar(_initial_accounts(enterprise)) != account.id:
            raise AccountError("请选择尚未首次激活的超级管理员")
        if account.normalized_email != normalized:
            raise AccountError("请复核已绑定的登录邮箱")
        return issue(db, account, "activation", None, run_id, directory.clock(), origin)

    return await cancellable_write(directory.engine, prepare)


def _pending_replacements(db: Session, enterprise: str, member_id: int) -> list[Account]:
    # 兼容旧版接任链接。忽略重发，避免误停 P4 另行开通或恢复的超管。
    last_change = (
        select(AccountEvent.kind)
        .where(
            AccountEvent.enterprise_id == enterprise,
            AccountEvent.account_id == Account.id,
            AccountEvent.kind != "issue_activation",
        )
        .order_by(AccountEvent.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return list(
        db.scalars(
            select(Account).where(
                Account.enterprise_id == enterprise,
                Account.member_id != member_id,
                Account.role == "super_admin",
                Account.status == "pending_activation",
                Account.id.in_(_initial_accounts(enterprise))
                | (last_change == "recover_super_admin"),
            )
        )
    )


async def reset_super_admin(
    directory: DirectorySync, uid: UUID, email: str, password: str, confirmation: str
) -> None:
    normalized = normalize_email(email)
    if not normalized:
        raise AccountError("登录邮箱缺失或无效")
    if password != confirmation:
        raise AccountError("两次输入的新密码不一致")
    try:
        TypeAdapter(Password).validate_python(password, strict=True)
    except ValidationError:
        raise AccountError("新密码须为 12 至 256 个字符") from None

    enterprise = directory.enterprise_id
    run_id = await directory.sync()
    encoded = await finish(asyncio.create_task(asyncio.to_thread(hasher.hash, password)))

    def apply(db: Session) -> None:
        member, account = _target(db, directory, run_id, uid)
        active = supervisors(db, enterprise)
        if len(active) > 1:
            raise AccountError("有多名可用超级管理员，请通过控制台账户管理处理")
        if not account or account.normalized_email != normalized:
            available_email(db, enterprise, email)

        previous = _pending_replacements(db, enterprise, member.id)
        if active and (not account or active[0] != account.id):
            previous.append(db.get_one(Account, active[0]))

        now = directory.clock()
        for former in previous:
            former.status = "disabled"
            revoke(db, former, now)
            record(db, former, "recovery_superseded", None, run_id, now)

        changed_email = not account or account.login_email != email.strip()
        if account:
            revoke(db, account, now)
        else:
            account = Account(enterprise_id=enterprise, member_id=member.id, session_version=1)
            db.add(account)
        account.login_email = email.strip()
        account.normalized_email = normalized
        account.password_hash = encoded
        account.role = "super_admin"
        account.status = "active"
        db.flush()
        if changed_email:
            record_email(db, account, run_id, now, "recovered", None)
        record(db, account, "reset_super_admin", None, run_id, now)

    await cancellable_write(directory.engine, apply)
