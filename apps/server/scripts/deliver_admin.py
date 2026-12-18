"""部署端核验唯一超管并交付链接，或在没有可用超管时指定接任人。"""

import argparse
import asyncio
import logging
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.accounts.emails import normalize_email
from app.accounts.lifecycle import issue, record, revoke, supervisors
from app.accounts.models import Account, AccountEvent
from app.accounts.service import AccountError, available_email, record_email, require_directory
from app.core.config import load_settings, public_origin
from app.core.database import check_database, open_database
from app.core.transactions import cancellable_write
from app.directory.models import Member
from app.directory.sync import DirectorySync
from app.integrations.codebuddy.client import CodeBuddyError
from app.integrations.codebuddy.enterprise import enterprise_client


def pending_replacements(db: Session, enterprise: str, member_id: int) -> list[Account]:
    # 链接可以反复交付。只看最近的状态变更，避免误停 P4 另行开通或恢复的超管。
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
                last_change == "recover_super_admin",
            )
        )
    )


async def deliver(directory: DirectorySync, mode: str, uid: UUID, email: str, origin: str) -> str:
    origin = public_origin(origin)
    enterprise = directory.enterprise_id
    normalized = normalize_email(email)
    if not normalized:
        raise AccountError("请核对登录邮箱")
    run_id = await directory.sync()

    def prepare(db: Session) -> str:
        if require_directory(db, directory).id != run_id:
            raise AccountError("本轮目录已变化，请重新核验")
        if not db.scalar(select(Account.id).where(Account.enterprise_id == enterprise)):
            raise AccountError("企业尚未初始化")
        member = db.scalar(
            select(Member).where(
                Member.enterprise_id == enterprise,
                Member.user_id == str(uid),
                Member.present,
                Member.enabled,
            )
        )
        if not member:
            raise AccountError("成员不在册或已禁用")
        account = db.scalar(
            select(Account).where(
                Account.enterprise_id == enterprise, Account.member_id == member.id
            )
        )
        if account and account.normalized_email != normalized:
            raise AccountError("请复核已绑定的登录邮箱")
        active = supervisors(db, enterprise)
        now = directory.clock()
        if mode == "reset":
            if not account or active != [account.id]:
                raise AccountError("仅可为唯一可用超级管理员重置")
            return issue(db, account, "reset", None, run_id, now, origin)
        if active:
            raise AccountError("已有可用超级管理员，请通过账户管理交付")
        if mode == "recover":
            for previous in pending_replacements(db, enterprise, member.id):
                previous.status = "disabled"
                revoke(db, previous, now)
                record(db, previous, "recovery_superseded", None, run_id, now)
            if account:
                revoke(db, account, now)
                account.status = "pending_activation"
                account.password_hash = None
                account.role = "super_admin"
            else:
                account = Account(
                    enterprise_id=enterprise,
                    member_id=member.id,
                    role="super_admin",
                    status="pending_activation",
                    session_version=1,
                    login_email=email.strip(),
                    normalized_email=available_email(db, enterprise, email),
                )
                db.add(account)
                db.flush()
                record_email(db, account, run_id, now, "recovered", None)
            record(db, account, "recover_super_admin", None, run_id, now)
        elif mode != "activation" or not account or account.role != "super_admin":
            raise AccountError("请选择待激活的超级管理员")
        return issue(db, account, "activation", None, run_id, now, origin)

    return await cancellable_write(directory.engine, prepare)


async def run(config: Path, mode: str, uid: UUID, email: str) -> str:
    settings = load_settings()
    with open_database(settings.data_dir) as engine:
        check_database(engine)
        async with enterprise_client(config) as client:
            return await deliver(
                DirectorySync(engine, client), mode, uid, email, settings.public_origin or ""
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True, help="已授权企业的受控配置文件")
    parser.add_argument(
        "mode",
        choices=["activation", "reset", "recover"],
        help="交付待激活链接、唯一超管忘密或指定接任人",
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        with open("/dev/tty", "w", encoding="utf-8") as terminal, warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            uid = UUID(getpass("请输入已核验的成员 UUID（不回显）").strip())
            email = getpass("请输入本人确认的登录邮箱（不回显）")
            link = asyncio.run(run(args.env_file, args.mode, uid, email))
            terminal.write("仅向本人交付，链接只展示一次。\n" + link + "\n")
            return 0
    except AccountError as error:
        print(f"操作中止，{error}")
    except (
        CodeBuddyError,
        GetPassWarning,
        ValueError,
        EOFError,
        OSError,
        RuntimeError,
        SQLAlchemyError,
    ):
        print("操作中止，请核对终端、配置、成员同步与数据目录")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
